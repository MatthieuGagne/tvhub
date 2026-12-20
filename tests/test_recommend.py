from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import db, library
from tvhub.config import RecommendConfig
from tvhub.deepseek import DeepSeekError
from tvhub.models import LogRequest, SearchHit, StreamOffer
from tvhub.recommend import (
    RankLine,
    RecommendationEngine,
    ScoredPick,
    parse_proposals,
    parse_ranking,
    rank_score,
    resolve_pick,
    score_item,
    select_final,
    titles_match,
)
from tvhub.resolver import RULES
from tvhub.tmdb import TmdbDetails, TmdbMovie


def test_titles_match_normalizes_punctuation_case_and_and():
    assert titles_match("The Witch", "the witch!")
    assert titles_match("Singin' in the Rain", "Singin in the Rain")
    assert titles_match("Fast & Furious", "Fast and Furious")
    assert not titles_match("The Witch", "The Vvitch")


def test_parse_ranking_ignores_unknown_and_cross_slot_ids():
    data = {"ranking": {"gem": [{"id": 5, "reason": "a"}, {"id": 99, "reason": "b"}, {"id": 5, "reason": "c"}],
                        "classic": [{"id": 6, "reason": "d"}]}}
    out = parse_ranking(data, {"new": [], "gem": [5], "classic": [7]})
    assert out == {"new": [], "gem": [(5, "a")], "classic": []}


def test_parse_ranking_tolerates_bad_entries_and_digit_ids():
    data = {"ranking": {"new": [
        "not a dict",
        {"id": 3, "reason": "r"},
        {"id": "4", "reason": "s"},
        {"id": True},
        {"id": "x"},
        {"reason": "no id"},
    ]}}
    out = parse_ranking(data, {"new": [3, 4], "gem": [], "classic": []})
    assert out == {"new": [(3, "r"), (4, "s")], "gem": [], "classic": []}
    assert parse_ranking({}, {"new": [3], "gem": [], "classic": []}) == {
        "new": [], "gem": [], "classic": [],
    }


def test_parse_proposals_strips_year_suffix():
    assert parse_proposals({"proposals": [{"title": "Thief (1981)", "reason": "r"}]}) == [("Thief", 1981, "r")]


def test_parse_proposals_skips_bad_entries_and_defaults_reason():
    data = {"proposals": [
        "not a dict",
        {"title": "  "},
        {"title": "Thief", "year": "1981"},
        {"title": "Heat", "year": 1995, "reason": "  crime epic  "},
    ]}
    assert parse_proposals(data) == [("Thief", 1981, ""), ("Heat", 1995, "crime epic")]


def test_parse_proposals_missing_list_raises():
    with pytest.raises(DeepSeekError):
        parse_proposals({})
    with pytest.raises(DeepSeekError):
        parse_proposals({"proposals": "nope"})


def test_rank_score_bounds():
    assert (rank_score(1, 4), rank_score(4, 4), rank_score(1, 1)) == (100.0, 0.0, 100.0)
    assert rank_score(2, 4) == pytest.approx(100.0 * (1 - 1 / 3))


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
        _pick("B1", 70, "tmdb"),
        _pick("B2", 60, "tmdb"),
    ]
    out = select_final(picks, batch_size=5, llm_share=0.6)
    assert [p.title for p in out] == ["L1", "L2", "L3", "B1", "B2"]


def test_select_final_fills_shortage_with_overflow_llm():
    picks = [_pick(f"L{i}", 100 - i, "llm") for i in range(6)] + [_pick("B", 10, "tmdb")]
    out = select_final(picks, batch_size=5, llm_share=0.6)
    assert len(out) == 5
    assert [p.title for p in out] == ["L0", "L1", "L2", "L3", "B"]


TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
HIT = SearchHit("Alpha", 2000, "https://images.justwatch.com/a.jpg", 101, "tm-1")
BETA_HIT = SearchHit("Beta", 2001, "https://images.justwatch.com/b.jpg", 102, "tm-2")
WATCHED_HIT = SearchHit("Watched", 1999, None, 103, "tm-3")


class FakeJustWatch(StubJustWatch):
    def __init__(
        self,
        hits: dict[str, tuple[SearchHit, tuple[StreamOffer, ...]]] | None = None,
        popular_list: list[tuple[SearchHit, tuple[StreamOffer, ...]]] | None = None,
    ) -> None:
        super().__init__()
        self.hits = dict(hits or {})
        self.popular_list = list(popular_list or [])
        self.search_calls = []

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


def setup_tmdb(*, include_watched: bool = False) -> StubTmdb:
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(
        1, "Seed", 1990, 100, "Dir", None, ((10, "Dir"),), ((20, "Actor"),),
    )
    recs = [
        TmdbMovie(101, "Alpha", 2000, 8.5, 600),
        TmdbMovie(102, "Beta", 2001, 7.5, 600),
    ]
    if include_watched:
        recs.append(TmdbMovie(103, "Watched", 1999, 8.2, 600))
    tmdb.recs[1] = recs
    return tmdb


def make_engine(
    tmp_path: Path,
    llm,
    *,
    tmdb: StubTmdb | None = None,
    justwatch: FakeJustWatch | None = None,
):
    tm = tmdb if tmdb is not None else setup_tmdb()
    jw = justwatch or FakeJustWatch({
        "alpha": (HIT, (TUBI,)),
        "beta": (BETA_HIT, (TUBI,)),
        "watched": (WATCHED_HIT, (TUBI,)),
    })
    engine = RecommendationEngine(
        tmp_path / "r.db",
        jw,
        tm,
        llm,
        RecommendConfig(slot_new=1, slot_gem=1, slot_classic=0, llm_share=0.5, cooldown_days=30),
        subscribed=["tubi"],
    )
    conn = db.connect(tmp_path / "r.db")
    try:
        with conn:
            library.sync_services(conn, RULES, ["tubi"])
    finally:
        conn.close()
    return engine, tm, jw


def seed_film(
    tmp_path: Path,
    tmdb_id: int = 1,
    title: str = "Seed",
    year: int = 1990,
    rating: float | None = 5.0,
    *,
    liked: bool = False,
    seen: bool = False,
) -> None:
    conn = db.connect(tmp_path / "r.db")
    try:
        with conn:
            film_id = library.find_or_create_film(conn, title=title, year=year, tmdb_id=tmdb_id)
            if seen:
                library.add_seen_film(conn, film_id, "test", "2026-12-01T00:00:00")
            else:
                library.add_diary_entry(
                    conn,
                    film_id,
                    LogRequest(watched_date=date(2026, 12, 1), rating=rating, liked=liked),
                    origin="app",
                )
    finally:
        conn.close()


def test_resolve_pick_matches_year_and_returns_justwatch_fields():
    jw = FakeJustWatch({"alpha": (HIT, (TUBI,))})
    resolved = resolve_pick(jw, "Alpha", 2000)
    assert resolved is not None
    assert (
        resolved.tmdb_id,
        resolved.title,
        resolved.year,
        resolved.justwatch_id,
        resolved.poster_url,
    ) == (101, "Alpha", 2000, "tm-1", None)
    assert resolved.available == ("tubi",)
    assert resolve_pick(jw, "Alpha", 1990) is None
    assert resolve_pick(jw, "Unknown", 2000) is None


def test_resolve_pick_rejects_justwatch_title_mismatch():
    jw = FakeJustWatch({"alpha": (SearchHit("Puss in Boots", 2000, None, 101, "tm-1"), ())})
    assert resolve_pick(jw, "Alpha", 2000) is None


def test_engine_has_no_letterboxd_attribute(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    assert not hasattr(engine, "letterboxd")


def test_pool_to_batch_marks_tmdb_source_and_matches_film_tmdb_id(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"picks": [{"title": "Beta", "year": 2001, "score": 55, "source": "tmdb", "reason": "pool match"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Beta"]
    item = result["items"][0]
    assert item["source"] == "tmdb"
    conn = db.connect(tmp_path / "r.db")
    row = conn.execute("SELECT tmdb_id FROM film WHERE id = ?", (item["film_id"],)).fetchone()
    conn.close()
    assert row["tmdb_id"] == 102


def test_pick_title_with_echoed_year_suffix_still_resolves(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"picks": [{"title": "Beta (2001)", "year": 2001, "score": 55, "source": "tmdb", "reason": "pool match"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Beta"]


def test_tmdb_down_completes_from_llm_and_justwatch_with_note(tmp_path: Path):
    tmdb = setup_tmdb()
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "llm", "reason": "fits"}]},
    ])
    engine, _, jw = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    tmdb.fail = True
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert result["items"][0]["source"] == "llm"
    assert result["batch"]["note"] == "TMDB unavailable: built from AI proposals and streaming titles only."
    assert jw.search_calls


def test_tmdb_down_without_seeds_sets_note(tmp_path: Path):
    tmdb = setup_tmdb()
    tmdb.fail = True
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "llm", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] == "TMDB unavailable: built from AI proposals and streaming titles only."


def test_healthy_tmdb_empty_pool_has_no_note(tmp_path: Path):
    tmdb = setup_tmdb()
    tmdb.recs[1] = []
    tmdb.top = []
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "llm", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] is None


def test_seen_candidate_tmdb_id_in_diary_is_never_persisted(tmp_path: Path):
    tmdb = setup_tmdb(include_watched=True)
    llm = FakeLLM([
        {"proposals": []},
        {"picks": [
            {"title": "Watched", "year": 1999, "score": 99, "source": "tmdb", "reason": "looks good"},
            {"title": "Alpha", "year": 2000, "score": 60, "source": "tmdb", "reason": "pool match"},
        ]},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    seed_film(tmp_path, 103, "Diary Title", 1999, 4.0)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert "Watched" not in llm.calls[1][1]
    conn = db.connect(tmp_path / "r.db")
    rows = conn.execute(
        "SELECT i.title, f.tmdb_id FROM recommendation_item i JOIN film f ON f.id = i.film_id"
    ).fetchall()
    conn.close()
    assert [(r["title"], r["tmdb_id"]) for r in rows] == [("Alpha", 101)]


def test_refresh_persists_ranked_batch_and_excludes_watched(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [
            {"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits taste"},
            {"title": "Watched", "year": 1999, "confidence": 95, "reason": "seen"},
        ]},
        {"picks": [
            {"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "both sources"},
            {"title": "Watched", "year": 1999, "score": 95, "source": "llm", "reason": "seen"},
            {"title": "Beta", "year": 2001, "score": 80, "source": "tmdb", "reason": "pool pick"},
        ]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    seed_film(tmp_path, 103, "Watched", 1999, None, seen=True)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    titles = [i["title"] for i in result["items"]]
    assert titles == ["Alpha", "Beta"]
    alpha = result["items"][0]
    assert alpha["source"] == "both"
    assert alpha["reason"] == "both sources"
    assert alpha["available"] == "Tubi"
    assert alpha["score"] == score_item(llm_confidence=90, pool_rank=1, pool_size=2, both=True)
    assert len(llm.calls) == 2
    assert "Watched" not in llm.calls[1][1]


def test_unavailable_picks_are_dropped(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [
            {"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"},
            {"title": "Beta", "year": 2001, "score": 80, "source": "tmdb", "reason": "pool pick"},
        ]},
    ])
    jw = FakeJustWatch({
        "alpha": (HIT, (TUBI,)),
        "beta": (BETA_HIT, ()),
    })
    engine, _, _ = make_engine(tmp_path, llm, justwatch=jw)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert result["items"][0]["available"] == "Tubi"


def test_streaming_candidates_are_offered_and_unavailable_ones_excluded(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 91, "source": "tmdb", "reason": "on Tubi"}]},
    ])
    jw = FakeJustWatch({"alpha": (HIT, (TUBI,))})
    jw.popular_list = [
        (HIT, (TUBI,)),
        (SearchHit("Off Service", 2001, None, 999, "tm-9"), ()),
        (SearchHit("Also Tubi", 2002, None, 102, "tm-2"), (TUBI,)),
    ]
    engine, _, _ = make_engine(tmp_path, llm, tmdb=StubTmdb(), justwatch=jw)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    prompt = llm.calls[1][1]
    assert "Streaming-available candidates" in prompt
    assert "Alpha (2000) — on Tubi" in prompt
    assert "Also Tubi (2002) — on Tubi" in prompt
    assert "Off Service" not in prompt


def test_v2_prompts_carry_no_exclusion_list(tmp_path: Path):
    llm = FakeLLM([{"proposals": []}, {"ranking": {}}])
    engine, _, _ = make_engine(tmp_path, llm)
    engine._propose_v2("likes slow cinema")
    engine._rank(
        "likes slow cinema",
        {"new": [], "gem": [RankLine(5, "Thief", 1981, "Michael Mann", ("crime", "heist", "neo-noir", "extra"))],
         "classic": []},
    )
    proposals_system, proposals_user = llm.calls[0]
    rank_system, rank_user = llm.calls[1]
    assert "Do not" not in proposals_system and "Do not" not in proposals_user
    assert "Do not" not in rank_system and "Do not" not in rank_user
    assert "Taste profile:\nlikes slow cinema" in proposals_user
    assert "20" in proposals_user and "Gem" in proposals_user and "Classic" in proposals_user
    assert "5. Thief (1981) — Michael Mann — crime, heist, neo-noir" in rank_user
    assert "extra" not in rank_user
    assert "Use only the listed ids" in rank_user


def test_rank_parses_response_against_shortlist(tmp_path: Path):
    llm = FakeLLM([{"ranking": {
        "new": [],
        "gem": [{"id": 5, "reason": "great"}, {"id": 99, "reason": "nope"}],
        "classic": [],
    }}])
    engine, _, _ = make_engine(tmp_path, llm)
    out = engine._rank("p", {"new": [], "gem": [RankLine(5, "Thief", None, None, ())], "classic": []})
    assert out == {"new": [], "gem": [(5, "great")], "classic": []}
    assert "5. Thief (?) — unknown director — " in llm.calls[0][1]


def test_profile_uses_diary_ratings_deduped_per_film(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    seed_film(tmp_path, 1, "Seed", 1990, 3.0)
    seed_film(tmp_path, 1, "Seed", 1990, 5.0)
    seed_film(tmp_path, 101, "Alpha", 2000, 4.0)
    seed_film(tmp_path, 102, "Beta", 2001, None, liked=True)
    lines = engine._build_profile().splitlines()
    assert "Rating distribution: 5★ x1, 4★ x1" in lines
    top_index = lines.index("Highest-rated films:")
    assert lines[top_index + 1] == "- Seed (1990): 5 stars"
    assert "- Alpha (2000): 4 stars" in lines
    assert "Other liked films: Beta" in lines


def test_failed_refresh_keeps_previous_ok_batch(tmp_path: Path):
    tmdb = setup_tmdb()
    llm1 = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm1, tmdb=tmdb)
    seed_film(tmp_path)
    first = engine.refresh()
    ok_id = first["batch"]["id"]

    llm2 = FakeLLM([DeepSeekError("boom")])
    engine2, _, _ = make_engine(tmp_path, llm2, tmdb=tmdb)
    with pytest.raises(DeepSeekError):
        engine2.refresh()
    latest = engine2.latest()
    assert latest["batch"]["id"] == ok_id
    assert latest["batch"]["status"] == "ok"
    assert latest["batch"]["note"] is None
    assert latest["last_error"] is not None
    assert "boom" in latest["last_error"]


def test_feedback_not_seen_moves_to_maybe_later_and_excludes_next_refresh(tmp_path: Path):
    tmdb = setup_tmdb()
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    engine.feedback(item_id, "not_seen")
    latest = engine.latest()
    assert latest["items"] == []
    assert [i["title"] for i in latest["maybe_later"]] == ["Alpha"]

    llm2 = FakeLLM([
        {"proposals": []},
        {"picks": []},
    ])
    engine2, _, _ = make_engine(tmp_path, llm2, tmdb=tmdb)
    with pytest.raises(ValueError, match="resolved"):
        engine2.refresh()
    assert "Alpha" not in llm2.calls[0][1]
    assert "Alpha" not in llm2.calls[1][1]


def test_feedback_seen_saves_to_diary_without_posting(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    out = engine.feedback(
        item_id, "seen", LogRequest(watched_date=date(2026, 12, 17), rating=4.5, liked=True)
    )
    assert out["lb_sync_state"] == "pending"
    assert out["diary_entry_id"]
    assert "error" not in out
    latest = engine.latest()
    assert latest["items"] == []


def test_feedback_seen_without_letterboxd_slug_stays_pending(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "confidence": 90, "reason": "fits"}]},
        {"picks": [{"title": "Alpha", "year": 2000, "score": 90, "source": "both", "reason": "fits"}]},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    batch = engine.refresh()
    item = batch["items"][0]
    conn = db.connect(tmp_path / "r.db")
    slug = conn.execute("SELECT letterboxd_slug FROM film WHERE id = ?", (item["film_id"],)).fetchone()
    conn.close()
    assert slug["letterboxd_slug"] is None

    out = engine.feedback(
        item["id"], "seen", LogRequest(watched_date=date(2026, 12, 17), rating=4.5, liked=True)
    )
    assert out["lb_sync_state"] == "pending"
    assert out["diary_entry_id"]
    latest = engine.latest()
    assert latest["items"] == []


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
    with pytest.raises(Exception):
        engine.run_refresh(batch_id)


def test_interrupted_refresh_is_failed_after_timeout(tmp_path: Path):
    # A server stopped mid-refresh leaves its batch 'running'; past the timeout it must not block Recommended.
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    engine.now = lambda: "2026-12-19T05:11:00+00:00"
    stuck = engine.start_refresh()
    engine.now = lambda: "2026-12-19T05:26:01+00:00"
    latest = engine.latest()
    assert latest["status"] == "failed"
    assert "interrupted" in latest["last_error"]
    assert engine.start_refresh() != stuck
