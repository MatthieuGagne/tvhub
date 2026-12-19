import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.config import RecommendConfig
from tvhub.deepseek import DeepSeekError
from tvhub.justwatch import JustWatchMatch
from tvhub.models import FilmInfo, SearchHit, StreamOffer
from tvhub.recommend import (
    RecommendationEngine,
    ScoredPick,
    resolve_pick,
    score_item,
    select_final,
    titles_match,
)


def test_titles_match_normalizes_punctuation_case_and_and():
    assert titles_match("The Witch", "the witch!")
    assert titles_match("Singin' in the Rain", "Singin in the Rain")
    assert titles_match("Fast & Furious", "Fast and Furious")
    assert not titles_match("The Witch", "The Vvitch")


def test_score_item_combines_both_signals():
    assert score_item(llm_confidence=88, pool_rank=None, pool_size=None, both=False) == 88
    assert score_item(llm_confidence=None, pool_rank=1, pool_size=10, both=False) == 100
    assert score_item(llm_confidence=None, pool_rank=5, pool_size=9, both=False) == 50
    assert score_item(llm_confidence=None, pool_rank=None, pool_size=None, both=False) == 0
    assert score_item(llm_confidence=88, pool_rank=1, pool_size=10, both=False) == 92.2
    assert score_item(llm_confidence=100, pool_rank=1, pool_size=10, both=True) == 100


def _pick(title: str, score: float, source: str) -> ScoredPick:
    return ScoredPick(title=title, year=2000, score=score, source=source, reason="why")


def test_select_final_caps_llm_share_and_keeps_order():
    picks = [
        _pick("L1", 99, "llm"),
        _pick("L2", 98, "llm"),
        _pick("L3", 97, "llm"),
        _pick("L4", 96, "llm"),
        _pick("B1", 70, "letterboxd"),
        _pick("B2", 60, "letterboxd"),
    ]
    out = select_final(picks, batch_size=5, llm_share=0.6)
    assert [p.title for p in out] == ["L1", "L2", "L3", "B1", "B2"]


def test_select_final_fills_shortage_with_overflow_llm():
    picks = [_pick(f"L{i}", 100 - i, "llm") for i in range(6)] + [_pick("B", 10, "letterboxd")]
    out = select_final(picks, batch_size=5, llm_share=0.6)
    assert len(out) == 5
    assert [p.title for p in out] == ["L0", "L1", "L2", "L3", "B"]


@dataclass
class FakeLetterboxd:
    film_info: dict[str, FilmInfo]
    recs_rows: list[dict]
    ratings: list[dict]
    watched: list[dict]

    def __post_init__(self) -> None:
        self.logged: list[tuple[str, object]] = []
        self.recs_calls: list[tuple[int, int]] = []

    def recs(self, *, pages: int = 6, limit: int = 300) -> list[dict]:
        self.recs_calls.append((pages, limit))
        return list(self.recs_rows)

    def cache_rows(self, kind: str, limit: int = 1000) -> list[dict]:
        if kind == "rating":
            return list(self.ratings)
        if kind == "watched":
            return list(self.watched)
        return []

    def slug_for_tmdb(self, tmdb_id: int) -> str:
        return f"tmdb-{tmdb_id}"

    def film(self, slug: str) -> FilmInfo:
        if slug not in self.film_info:
            from tvhub.letterboxd import LbdNotFound
            raise LbdNotFound("film", slug)
        return self.film_info[slug]

    def log(self, slug: str, req: object) -> str:
        self.logged.append((slug, req))
        return "posted"


class FakeJustWatch:
    def __init__(self, hits: dict[str, tuple[SearchHit, tuple[StreamOffer, ...]]]) -> None:
        self.hits = hits
        self.search_calls: list[str] = []
        self.popular_list: list[tuple[SearchHit, tuple[StreamOffer, ...]]] = []

    def search(self, query: str):
        self.search_calls.append(query)
        key = query.casefold()
        return [self.hits[key]] if key in self.hits else []

    def popular(self, first: int = 100, offset: int = 0):
        return list(self.popular_list)


class FakeLLM:
    def __init__(self, responses: list) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def require_key(self) -> None:
        return None

    def complete_json(self, system: str, user: str) -> dict:
        self.calls.append((system, user))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


FILM = FilmInfo("tmdb-101", "Alpha", 2000, None, None, None, 101)
HIT = SearchHit("Alpha", 2000, "https://images.justwatch.com/a.jpg", 101, "tm-1")


def make_engine(tmp_path: Path, llm: FakeLLM, letterboxd: FakeLetterboxd | None = None, justwatch: FakeJustWatch | None = None):
    lb = letterboxd or FakeLetterboxd(
        film_info={FILM.slug: FILM},
        recs_rows=[{"name": "Alpha", "year": 2000, "url": "https://letterboxd.com/film/alpha/", "score": 19.0, "rank": 1, "reasons": []}],
        ratings=[],
        watched=[],
    )
    jw = justwatch or FakeJustWatch({"alpha": (HIT, (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),))})
    engine = RecommendationEngine(
        tmp_path / "r.db",
        lb,
        jw,
        llm,
        RecommendConfig(batch_size=2, llm_share=0.5, cooldown_days=30),
        subscribed=["tubi"],
    )
    conn = db.connect(tmp_path / "r.db")
    library.sync_services(conn, __import__("tvhub.resolver", fromlist=["RULES"]).RULES, ["tubi"])
    conn.close()
    return engine, lb, jw


def test_resolve_pick_rejects_wrong_year_and_missing():
    jw = FakeJustWatch({"alpha": (HIT, ())})
    lb = FakeLetterboxd({FILM.slug: FILM}, [], [], [])
    assert resolve_pick(jw, lb, "Alpha", 2000) is not None
    assert resolve_pick(jw, lb, "Alpha", 1990) is None
    assert resolve_pick(jw, lb, "Unknown", 2000) is None


def test_resolve_pick_rejects_letterboxd_title_mismatch():
    jw = FakeJustWatch({"alpha": (HIT, ())})
    other = FilmInfo("tmdb-101", "Puss in Boots", 2000, None, None, None, 101)
    lb = FakeLetterboxd({other.slug: other}, [], [], [])
    assert resolve_pick(jw, lb, "Alpha", 2000) is None


def test_refresh_persists_ranked_batch_and_excludes_watched(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [
            {"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits taste"},
            {"title": "Watched", "year": 1999, "confidence": 95, "reason": "seen"},
        ]},
        {"picks": [
            {"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "both sources"},
            {"title": "Watched", "year": 1999, "score": 95, "source": "llm", "reason": "seen"},
            {"title": "Beta", "year": 2001, "score": 80, "source": "letterboxd", "reason": "lbd pick"},
        ]},
    ])
    beta = FilmInfo("tmdb-102", "Beta", 2001, None, None, None, 102)
    lb = FakeLetterboxd(
        film_info={FILM.slug: FILM, beta.slug: beta},
        recs_rows=[
            {"name": "Alpha", "year": 2000, "url": "https://letterboxd.com/film/alpha/", "score": 19.0, "rank": 1, "reasons": []},
            {"name": "Beta", "year": 2001, "url": "https://letterboxd.com/film/beta/", "score": 18.0, "rank": 2, "reasons": []},
        ],
        ratings=[],
        watched=[{"name": "Watched", "year": 1999, "url": "https://letterboxd.com/film/watched/"}],
    )
    jw = FakeJustWatch({
        "alpha": (HIT, (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),)),
        "beta": (
            SearchHit("Beta", 2001, "https://images.justwatch.com/b.jpg", 102, "tm-2"),
            (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/2"),),
        ),
        "watched": (SearchHit("Watched", 1999, None, 103, "tm-3"), ()),
    })
    engine, _, _ = make_engine(tmp_path, llm, lb, jw)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    titles = [i["title"] for i in result["items"]]
    assert titles == ["Alpha", "Beta"]
    alpha = result["items"][0]
    assert alpha["source"] == "both"
    assert alpha["reason"] == "both sources"
    assert alpha["available"] == "Tubi"
    assert alpha["score"] == score_item(llm_confidence=90, pool_rank=1, pool_size=2, both=True)
    # second LLM call received the blind proposal and the lbd pool but not the watched film as eligible
    assert len(llm.calls) == 2
    # watched film excluded before blend prompt
    assert "Watched" not in llm.calls[1][1]
    assert lb.recs_calls == [(6, 300)]


def test_unavailable_picks_are_dropped(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [
            {"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"},
            {"title": "Beta", "year": 2001, "score": 80, "source": "letterboxd", "reason": "lbd pick"},
        ]},
    ])
    beta = FilmInfo("tmdb-102", "Beta", 2001, None, None, None, 102)
    lb = FakeLetterboxd(
        film_info={FILM.slug: FILM, beta.slug: beta},
        recs_rows=[
            {"name": "Alpha", "year": 2000, "url": "https://letterboxd.com/film/alpha/", "score": 19.0, "rank": 1, "reasons": []},
            {"name": "Beta", "year": 2001, "url": "https://letterboxd.com/film/beta/", "score": 18.0, "rank": 2, "reasons": []},
        ],
        ratings=[],
        watched=[],
    )
    jw = FakeJustWatch({
        "alpha": (HIT, (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),)),
        "beta": (SearchHit("Beta", 2001, "https://images.justwatch.com/b.jpg", 102, "tm-2"), ()),
    })
    engine, _, _ = make_engine(tmp_path, llm, lb, jw)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert result["items"][0]["available"] == "Tubi"


def test_streaming_candidates_are_offered_and_unavailable_ones_excluded(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 91, "source": "letterboxd", "reason": "on Tubi"}]},
    ])
    jw = FakeJustWatch({"alpha": (HIT, (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),))})
    jw.popular_list = [
        (HIT, (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),)),
        (SearchHit("Off Service", 2001, None, 999, "tm-9"), ()),
        (SearchHit("Also Tubi", 2002, None, 102, "tm-2"), (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/2"),)),
    ]
    lb = FakeLetterboxd(film_info={FILM.slug: FILM}, recs_rows=[], ratings=[], watched=[])
    engine, _, _ = make_engine(tmp_path, llm, lb, jw)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    prompt = llm.calls[1][1]
    assert "Streaming-available candidates" in prompt
    assert "Alpha (2000) — on Tubi" in prompt
    assert "Also Tubi (2002) — on Tubi" in prompt
    assert "Off Service" not in prompt


def test_failed_refresh_keeps_previous_ok_batch(tmp_path: Path):
    llm1 = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm1)
    first = engine.refresh()
    ok_id = first["batch"]["id"]

    llm2 = FakeLLM([DeepSeekError("boom")])
    engine2, _, _ = make_engine(tmp_path, llm2)
    with pytest.raises(DeepSeekError):
        engine2.refresh()
    latest = engine2.latest()
    assert latest["batch"]["id"] == ok_id
    assert latest["batch"]["status"] == "ok"
    assert latest["last_error"] is not None
    assert "boom" in latest["last_error"]


def test_feedback_not_seen_moves_to_maybe_later_and_excludes_next_refresh(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    engine.feedback(item_id, "not_seen")
    latest = engine.latest()
    assert latest["items"][0]["feedback"] == "not_seen"
    assert [i["title"] for i in latest["maybe_later"]] == ["Alpha"]

    llm2 = FakeLLM([
        {"proposals": []},
        {"picks": []},
    ])
    engine2, _, _ = make_engine(tmp_path, llm2)
    with pytest.raises(ValueError, match="resolved"):
        engine2.refresh()
    # The excluded film must not have been offered to the LLM in either prompt.
    assert "Alpha" not in llm2.calls[0][1]
    assert "Alpha" not in llm2.calls[1][1]


def test_feedback_seen_posts_to_letterboxd_and_local_diary(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, lb, _ = make_engine(tmp_path, llm)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    from tvhub.models import LogRequest
    from datetime import date
    out = engine.feedback(item_id, "seen", LogRequest(watched_date=date(2026, 12, 17), rating=4.5, liked=True))
    assert out["lb_sync_state"] == "synced"
    assert len(lb.logged) == 1
    assert lb.logged[0][0] == "tmdb-101"
    latest = engine.latest()
    assert latest["items"][0]["feedback"] == "seen"


def test_feedback_seen_without_letterboxd_slug_stays_pending(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, lb, _ = make_engine(tmp_path, llm)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    film_id = batch["items"][0]["film_id"]
    conn = db.connect(tmp_path / "r.db")
    with conn:
        conn.execute("UPDATE film SET letterboxd_slug = NULL WHERE id = ?", (film_id,))
    conn.close()

    from datetime import date
    from tvhub.models import LogRequest

    out = engine.feedback(item_id, "seen", LogRequest(watched_date=date(2026, 12, 17), rating=4.5, liked=True))
    assert out["lb_sync_state"] == "pending"
    assert out["diary_entry_id"]
    assert lb.logged == []
    latest = engine.latest()
    assert latest["items"][0]["feedback"] == "seen"


def test_missing_key_is_rejected_before_creating_running_batch(tmp_path: Path):

    class NoKeyLLM:
        def require_key(self) -> None:
            from tvhub.deepseek import DeepSeekMissing
            raise DeepSeekMissing("DEEPSEEK_API_KEY is not set")

        def complete_json(self, system: str, user: str) -> dict:
            raise AssertionError("not called")

    engine, _, _ = make_engine(tmp_path, NoKeyLLM())
    from tvhub.deepseek import DeepSeekMissing
    with pytest.raises(DeepSeekMissing):
        engine.refresh()
    assert engine.latest()["batch"] is None


def test_running_batch_blocks_second_refresh(tmp_path: Path):
    llm = FakeLLM([])
    engine, _, _ = make_engine(tmp_path, llm)
    batch_id = engine.start_refresh()
    from tvhub.core import Conflict
    with pytest.raises(Conflict):
        engine.start_refresh()
    assert engine.latest()["status"] == "running"
    # leave no running row behind for out-of-order cleanup: run it to completion
    with pytest.raises(Exception):
        engine.run_refresh(batch_id)
