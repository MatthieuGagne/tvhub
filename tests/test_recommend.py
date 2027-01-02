import json
import sqlite3
import threading
from collections import Counter
from dataclasses import replace
from datetime import date
from pathlib import Path

import lightgbm as lgb
import pytest

from fake_embedder import FakeEmbedder
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import db, diary_entry, identity, library, offers
from tvhub.config import RecommendConfig
from tvhub.deepseek import DeepSeekError
from tvhub.models import LogRequest, SearchHit, StreamOffer
from tvhub.reco import artifacts as art
from tvhub.reco import ranker as reco_ranker
from tvhub.reco.features import FEATURE_NAMES, Profile, film_features
from tvhub.reco.neighbors import NeighborSet
from tvhub.reco.retrieve import NEIGHBOUR_SEEDS
from tvhub.recommend import (
    Candidate,
    RankLine,
    RecommendationEngine,
    parse_proposals,
    parse_ranking,
    resolve_pick,
    titles_match,
)
from tvhub.resolver import RULES
from tvhub.taste import DiaryFilm, build_weights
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


def test_candidate_score_is_its_taste_score():
    meta = library.FilmMeta(1, (), (), (), (), "1990-01-01", 7.0, 500)
    candidate = Candidate(1, "A", 1990, meta, "gem", "tmdb", 80.06, "r")
    assert candidate.code_score == 80.06
    assert candidate.score == 80.1


TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
HIT = SearchHit("Alpha", 2000, "https://images.justwatch.com/a.jpg", 101, "tm-1")
BETA_HIT = SearchHit("Beta", 2001, "https://images.justwatch.com/b.jpg", 102, "tm-2")
WATCHED_HIT = SearchHit("Watched", 1999, None, 103, "tm-3")


class FakeJustWatch(StubJustWatch):
    def __init__(
        self,
        hits: dict[str, tuple[SearchHit, tuple[StreamOffer, ...]]] | None = None,
    ) -> None:
        super().__init__()
        self.hits = dict(hits or {})
        self.search_calls = []

    def search(self, query: str):
        self.search_calls.append(query)
        key = query.casefold()
        return [self.hits[key]] if key in self.hits else []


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


SEED_DIRECTORS = ((10, "Dir"),)
SEED_CAST = ((20, "Actor"),)
SEED_KEYWORDS = ((50, "crime"), (51, "drama"), (52, "extra"))


def make_details(
    tmdb_id: int,
    title: str,
    year: int | None,
    *,
    votes: int = 600,
    avg: float = 7.5,
    directors: tuple[tuple[int, str], ...] = SEED_DIRECTORS,
    cast: tuple[tuple[int, str], ...] = SEED_CAST,
    keywords: tuple[tuple[int, str], ...] = SEED_KEYWORDS,
    release_date: str | None = None,
    poster_url: str | None = None,
) -> TmdbDetails:
    return TmdbDetails(
        tmdb_id,
        title,
        year,
        100,
        directors[0][1] if directors else None,
        None,
        directors=directors,
        cast=cast,
        poster_url=poster_url,
        keywords=keywords,
        release_date=release_date or (f"{year}-01-01" if year is not None else None),
        vote_average=avg,
        vote_count=votes,
    )


def add_movie(
    tmdb: StubTmdb,
    tmdb_id: int,
    title: str,
    year: int | None,
    *,
    votes: int = 600,
    release_date: str | None = None,
    **kwargs,
) -> TmdbMovie:
    details = make_details(
        tmdb_id, title, year, votes=votes, release_date=release_date, **kwargs
    )
    tmdb.movies[tmdb_id] = details
    return TmdbMovie(tmdb_id, title, year, details.vote_average, votes, details.release_date)


def setup_tmdb(*, include_watched: bool = False) -> StubTmdb:
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600, avg=8.5)
    beta = add_movie(tmdb, 102, "Beta", 2001, votes=600, avg=7.5)
    tmdb.search_results["Alpha"] = [alpha]
    tmdb.search_results["Beta"] = [beta]
    recs = [alpha, beta]
    if include_watched:
        recs.append(TmdbMovie(103, "Watched", 1999, 8.2, 600))
    tmdb.recs[1] = recs
    return tmdb


def jw_hits(
    *specs: tuple[int, str, int | None, tuple[StreamOffer, ...]]
) -> dict[str, tuple[SearchHit, tuple[StreamOffer, ...]]]:
    out = {}
    for tmdb_id, title, year, offers in specs:
        out[title.casefold()] = (SearchHit(title, year, None, tmdb_id, f"tm-{tmdb_id}"), offers)
    return out


def default_hits() -> dict[str, tuple[SearchHit, tuple[StreamOffer, ...]]]:
    return jw_hits(
        (101, "Alpha", 2000, (TUBI,)),
        (102, "Beta", 2001, (TUBI,)),
        (103, "Watched", 1999, (TUBI,)),
    )


def make_engine(
    tmp_path: Path,
    llm,
    *,
    tmdb: StubTmdb | None = None,
    justwatch: FakeJustWatch | None = None,
    config: RecommendConfig | None = None,
    neighbors=None,
    embedder=None,
):
    tm = tmdb if tmdb is not None else setup_tmdb()
    jw = justwatch or FakeJustWatch(default_hits())
    cfg = config or RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine = RecommendationEngine(
        db.Database(tmp_path / "r.db"),
        jw,
        tm,
        llm,
        cfg,
        neighbors=neighbors,
        embedder=embedder or (lambda: FakeEmbedder()),
    )
    engine.now = lambda: "2026-12-20T12:00:00+00:00"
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
            film_id = identity.find_or_create(conn, title=title, year=year, tmdb_id=tmdb_id)
            if seen:
                library.add_seen_film(conn, film_id, "test", "2026-12-01T00:00:00")
            else:
                diary_entry.insert(
                    conn,
                    film_id,
                    LogRequest(watched_date=date(2026, 12, 1), rating=rating, liked=liked),
                    origin="app",
                )
    finally:
        conn.close()


MOOD_PARSE = {
    "anchors": [], "genres": ["horror"], "keywords": [], "era": None,
    "vibe": "scary",
}
MOOD_PROPOSE = {"proposals": []}
MOOD_PROPOSE_ALPHA = {"proposals": [{"title": "Alpha", "year": 2000, "reason": "x"}]}
MOOD_RANK = {"ranking": {"gem": [{"id": 101, "reason": "fits your mood"}]}}


NORMAL_RESPONSES = [
    {"proposals": [{"title": "Alpha", "year": 2000, "reason": "x"}]},
    {"ranking": {"gem": [{"id": 101, "reason": "normal reason"}]}},
]


def mood_engine(tmp_path, responses=None):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600, avg=8.5)
    tmdb.movies[101] = replace(tmdb.movies[101], genres=("Horror",))
    tmdb.recs[1] = [alpha]
    tmdb.discover_results = [alpha]
    llm = FakeLLM(responses or [MOOD_PARSE, MOOD_PROPOSE, MOOD_RANK])
    engine, tmdb, jw = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path, 1, "Seed", 1990)
    return engine, tmdb, jw, llm


def test_set_mood_builds_mood_batch_and_pool(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    result = engine.latest()
    assert result["mood"]["status"] == "ok"
    assert result["mood"]["prompt"] == "scary horror"
    assert result["batch"]["mood"] == "scary horror"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert result["items"][0]["source"] == "tmdb"


def test_mood_surfaces_film_carrying_only_some_parsed_genres(tmp_path):
    # #239: "slow-burn French thrillers from the 70s" parsed as Thriller+Crime+Drama, 1970s, FR.
    parse = {
        "anchors": [], "genres": ["thriller", "crime", "drama"], "keywords": [],
        "era": {"from": 1970, "to": 1979}, "country": "FR", "vibe": "slow burn",
    }
    engine, tmdb, jw, llm = mood_engine(tmp_path, [parse, MOOD_PROPOSE, MOOD_RANK])
    tmdb.movies[101] = replace(
        tmdb.movies[101], genres=("Thriller", "Crime"), countries=("FR",), release_date="1975-03-01",
    )
    engine.set_mood("slow-burn French thrillers from the 70s", once=False)
    engine.run_mood()
    result = engine.latest()
    assert result["mood"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]


def test_latest_answers_running_promptly_at_every_mood_step(tmp_path, monkeypatch):
    # #240: a poll during the availability loop hung ~30 s (the refill held the process-wide libsql
    # transaction lock across JustWatch/TMDB calls), the app's 15 s timeout fired and it stopped waiting.
    ready: set[str] = set()

    def local_libsql(path, turso=None):
        conn = db._open_libsql(path, sync_url=None, auth_token=None)
        if str(path) not in ready:
            db.init_schema(conn)
            ready.add(str(path))
        return conn

    monkeypatch.setattr(db, "connect", local_libsql)
    seen: list[tuple[str, object]] = []

    def probe(step: str) -> None:
        out: list = []
        t = threading.Thread(target=lambda: out.append(engine.latest()["status"]), daemon=True)
        t.start()
        t.join(timeout=5)
        seen.append((step, out[0] if out else "blocked"))

    class ProbingLLM(FakeLLM):
        def complete_json(self, system: str, user: str) -> dict:
            probe(f"llm{len(self.calls)}")
            return super().complete_json(system, user)

    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.llm = ProbingLLM([MOOD_PARSE, MOOD_PROPOSE_ALPHA, MOOD_RANK])
    jw_search, tmdb_search = jw.search, tmdb.search

    def probing_jw_search(query: str):
        probe("justwatch")
        return jw_search(query)

    def probing_tmdb_search(*args, **kwargs):
        probe("tmdb")
        return tmdb_search(*args, **kwargs)

    jw.search = probing_jw_search
    tmdb.search = probing_tmdb_search
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    assert [step for step, _ in seen] == ["llm0", "llm1", "tmdb", "justwatch", "llm2"]
    assert all(status == "running" for _, status in seen), seen
    assert engine.latest()["batch"]["mood"] == "scary horror"


def anchored_mood(tmp_path, anchors, hits):
    parse = {"anchors": anchors, "genres": ["horror"], "keywords": [], "era": None, "vibe": "scary"}
    engine, tmdb, jw, llm = mood_engine(tmp_path, [parse, MOOD_PROPOSE, MOOD_RANK])
    tmdb.search_results["The Thing"] = hits
    engine.set_mood("horror like The Thing", once=False)
    engine.run_mood()
    return engine, tmdb


def test_mood_anchor_skips_a_first_hit_with_another_title(tmp_path):
    # #234: anchors took the first TMDB search hit, whatever its title.
    engine, _ = anchored_mood(
        tmp_path, ["The Thing"], [TmdbMovie(900, "The Things We Lost", 2010), TmdbMovie(1091, "The Thing", 1982)]
    )
    assert engine.latest()["mood"]["parsed"]["anchor_ids"] == [1091]


def test_mood_anchor_year_rules_out_a_remake_and_unmatched_anchor_is_dropped(tmp_path):
    engine, _ = anchored_mood(
        tmp_path, [{"title": "The Thing", "year": 1982}], [TmdbMovie(2011, "The Thing", 2011)]
    )
    parsed = engine.latest()["mood"]["parsed"]
    assert parsed["anchor_ids"] == []
    assert parsed["anchors"] == []


def test_unmatched_mood_anchor_is_cached_as_a_tmdb_miss(tmp_path):
    engine, tmdb = anchored_mood(tmp_path, ["The Thing"], [TmdbMovie(900, "Something Else", 2010)])
    with db.Database(tmp_path / "r.db").connect() as conn:
        assert library.get_tmdb_miss(conn, "search:The Thing:None", "2000-01-01")


def test_mood_with_nothing_available_errors_instead_of_refilling_forever(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    jw.hits.clear()  # Alpha passes the mood filters but nothing is streamable
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    result = engine.latest()
    assert result["mood"]["status"] == "error"
    assert result["status"] != "running"
    assert len(llm.calls) == 2  # parse + proposals only: no ranking, no refill restarted


def test_clear_mood_returns_to_normal_pool(tmp_path):
    engine, tmdb, jw, llm = mood_engine(
        tmp_path, NORMAL_RESPONSES + [MOOD_PARSE, MOOD_PROPOSE, MOOD_RANK]
    )
    engine.refresh()  # normal batch and pool
    normal_title = engine.latest()["items"][0]["title"]
    beta = add_movie(tmdb, 102, "Beta", 2001, votes=600, avg=8.5)
    tmdb.movies[102] = replace(tmdb.movies[102], genres=("Horror",))
    tmdb.discover_results = [tmdb.recs[1][0], beta]
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    assert engine.latest()["batch"]["mood"] == "scary horror"
    after = engine.clear_mood()
    assert after["mood"] is None
    assert after["batch"]["mood"] is None
    assert after["items"][0]["title"] == normal_title


def test_mood_parse_error_leaves_feed_untouched(tmp_path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600, avg=8.5)
    tmdb.recs[1] = [alpha]
    llm = FakeLLM([NORMAL_RESPONSES[0], NORMAL_RESPONSES[1], DeepSeekError("down")])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path, 1, "Seed", 1990)
    engine.refresh()
    before = engine.latest()
    engine.set_mood("horror like X", once=False)
    engine.run_mood()
    now = engine.latest()
    assert now["mood"]["status"] == "error"
    assert "DeepSeek" in now["mood"]["error"] or "unavailable" in now["mood"]["error"]
    assert now["batch"]["id"] == before["batch"]["id"]


def test_card_rating_becomes_a_training_label(tmp_path: Path):
    from tvhub.reco.labels import load_training

    engine, _, _ = make_engine(tmp_path, FakeLLM([{"proposals": []}, {"ranking": {}}]))
    seed_film(tmp_path)
    [item] = engine.refresh()["items"]
    engine.feedback(item["id"], "seen", LogRequest(watched_date=date(2026, 12, 20), rating=1.5))
    conn = db.connect(tmp_path / "r.db")
    try:
        tmdb_id = conn.execute("SELECT tmdb_id FROM film WHERE id = ?", (item["film_id"],)).fetchone()[0]
        labels = {meta.tmdb_id: label for meta, label in load_training(conn)}
    finally:
        conn.close()
    assert labels[tmdb_id] == (0, 1.0)


def test_once_mood_clears_after_all_items_answered(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.set_mood("scary horror", once=True)
    engine.run_mood()
    item_id = engine.latest()["items"][0]["id"]
    engine.feedback(item_id, "dismissed")
    result = engine.latest()
    assert result["mood"] is None


def test_feedback_for_stale_mood_batch_does_not_clear_current_mood(tmp_path):
    engine, tmdb, jw, llm = mood_engine(tmp_path)
    engine.set_mood("scary horror", once=True)
    engine.run_mood()
    stale_item_id = engine.latest()["items"][0]["id"]
    engine.set_mood("classic westerns", once=True)
    engine.feedback(stale_item_id, "dismissed")
    result = engine.latest()
    assert result["mood"] is not None
    assert result["mood"]["prompt"] == "classic westerns"


def test_mood_refill_includes_llm_proposals_and_feeds_prompt(tmp_path):
    propose = {"proposals": [{"title": "Proposed", "year": 2002, "reason": "moody"}]}
    rank = {"ranking": {"gem": [{"id": 151, "reason": "fits your mood"}]}}
    engine, tmdb, jw, llm = mood_engine(
        tmp_path, [MOOD_PARSE, propose, rank]
    )
    proposed = add_movie(tmdb, 151, "Proposed", 2002, votes=600, avg=8.5)
    tmdb.movies[151] = replace(tmdb.movies[151], genres=("Horror",))
    tmdb.search_results["Proposed"] = [proposed]
    tmdb.discover_results = []
    engine.justwatch.hits["proposed"] = (
        SearchHit("Proposed", 2002, None, 151, "tm-151"), (TUBI,)
    )
    engine.set_mood("scary horror", once=False)
    engine.run_mood()
    result = engine.latest()
    assert result["mood"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Proposed"]
    assert result["items"][0]["source"] == "llm"
    proposal_call = llm.calls[1][1]
    assert "scary horror" in proposal_call
    assert "Taste profile:" not in proposal_call


def batch_stats(result: dict) -> dict:
    stats = result["batch"]["stats"]
    assert isinstance(stats, dict)
    return stats


def store_ranker(db_path: Path, now: str) -> str:
    rows = [([1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), 1, 1.0) for _ in range(20)]
    rows += [([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2), 0, 1.0) for _ in range(20)]
    model = reco_ranker.train(rows).model_to_string()
    conn = db.connect(db_path)
    try:
        with conn:
            version = conn.execute(
                "INSERT INTO reco_version (created_at) VALUES (?)", (now,)
            ).lastrowid
        art.put_model(conn, int(version), model, {"ndcg": 0.5, "hit_rate": 0.5}, now)
    finally:
        conn.close()
    return model


class FakeNeighbors:
    def __init__(self, by_film):
        self.by_film, self.calls = by_film, []

    def for_film(self, tmdb_id, conn=None):
        self.calls.append(tmdb_id)
        return self.by_film.get(tmdb_id, NeighborSet([], []))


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


def test_refresh_fills_slots_and_saves_score_parts(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = [
        add_movie(tmdb, 201, "Fresh One", 2025, votes=120, release_date="2025-02-01"),
        add_movie(tmdb, 202, "Fresh Two", 2025, votes=300, release_date="2025-06-01"),
        add_movie(tmdb, 301, "Hidden Gem", 1999, votes=500, release_date="1999-05-01"),
        add_movie(tmdb, 302, "Second Gem", 1998, votes=700, release_date="1998-04-01"),
        add_movie(tmdb, 303, "Third Gem", 2001, votes=800, release_date="2001-01-01"),
        add_movie(tmdb, 401, "Old Classic", 1975, votes=9000, release_date="1975-01-01"),
        add_movie(tmdb, 402, "Another Classic", 1960, votes=6000, release_date="1960-01-01"),
    ]
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(*[(m.tmdb_id, m.title, m.year, (TUBI,)) for m in recs]))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {
            "new": [{"id": 201, "reason": "fresh pick"}, {"id": 202, "reason": "second"}],
            "gem": [
                {"id": 301, "reason": "gem one"},
                {"id": 302, "reason": "gem two"},
                {"id": 303, "reason": "gem three"},
            ],
            "classic": [{"id": 401, "reason": "classic one"}, {"id": 402, "reason": "second"}],
        }},
    ])
    cfg = RecommendConfig(
        slot_new=1, slot_gem=2, slot_classic=1, favourite_directors=(), cooldown_days=30,
        chunk_size=4, pool_floor=4,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    items = result["items"]
    # Selection is relevance-ordered MMR under the quotas (3 deep cuts, 2 recent), not slot counts.
    assert Counter(i["slot"] for i in items) == {"gem": 2, "new": 2}
    assert [i["title"] for i in items] == ["Hidden Gem", "Second Gem", "Fresh One", "Fresh Two"]
    assert [i["score"] for i in items] == [100.0, 100.0, 0.0, 0.0]
    assert {i["title"]: i["vote_count"] for i in items} == {
        "Fresh One": 120, "Fresh Two": 300, "Hidden Gem": 500, "Second Gem": 700,
    }
    for item in items:
        assert item["taste_score"] is not None
        assert item["ranker_fit"] is None
        assert item["score"] == round(item["pool_score"], 1)
        assert item["vote_average"] is not None
    stats = batch_stats(result)
    assert stats["slots"] == {"new": 2, "gem": 2, "classic": 0}
    assert stats["degraded"] is False
    assert set(stats["drops"]) == {"excluded", "unresolved", "unavailable", "duplicate"}
    assert all(v == 0 for v in stats["drops"].values())


def test_unavailable_shortlist_falls_through_to_unranked_candidates(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = [
        add_movie(tmdb, 300 + i, f"Gem {i}", 1990 + i, votes=500, release_date=f"{1990 + i}-01-01")
        for i in range(5)
    ]
    tmdb.recs[1] = recs
    # Only the candidate past the 3-film shortlist is on a subscribed service.
    shortlisted = {300, 301, 302}
    jw = FakeJustWatch(jw_hits(*[
        (m.tmdb_id, m.title, m.year, () if m.tmdb_id in shortlisted else (TUBI,)) for m in recs
    ]))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": i, "reason": "r"} for i in sorted(shortlisted)], "classic": []}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    [item] = result["items"]
    assert item["title"] in {"Gem 3", "Gem 4"}
    assert item["reason"] == "Directed by Dir · crime, drama"
    assert batch_stats(result)["drops"]["unavailable"] == 3


def test_loved_film_label_needs_two_shared_keywords_and_adds_no_boost(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(
        1, "Lost Highway", 1997, votes=1000,
        directors=((9, "Fav Director"),), keywords=((1, "noir"), (2, "identity"), (3, "jazz")),
    )
    recs = [
        add_movie(tmdb, 301, "Close Kin", 1999, votes=500, release_date="1999-01-01",
                  keywords=((1, "noir"), (2, "identity"))),
        add_movie(tmdb, 302, "Loose Kin", 1998, votes=500, release_date="1998-01-01",
                  keywords=((1, "noir"), (7, "beach"))),
    ]
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(*[(m.tmdb_id, m.title, m.year, (TUBI,)) for m in recs]))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 301, "reason": "a"}, {"id": 302, "reason": "b"}], "classic": []}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=("Fav Director",), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path, title="Lost Highway", year=1997)
    items = {i["title"]: i for i in engine.refresh()["items"]}
    assert items["Close Kin"]["reason"] == "Because you loved Lost Highway · a"
    assert items["Loose Kin"]["reason"] == "b"
    assert all(i["score"] == round(i["pool_score"], 1) for i in items.values())


def test_deepseek_down_still_builds_batch_with_note(tmp_path: Path):
    llm = FakeLLM([DeepSeekError("down"), DeepSeekError("down")])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] == "AI ranking unavailable: ranked by taste only."
    assert result["items"]
    assert all(i["reason"].startswith("Directed by Dir · crime, drama") for i in result["items"])
    assert batch_stats(result)["degraded"] is True


def test_deepseek_ranking_order_changes_only_reasons_not_scores(tmp_path: Path):
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )

    def run(base: Path, ranking: list[dict]) -> dict[str, dict]:
        base.mkdir()
        tmdb = setup_tmdb()
        llm = FakeLLM([
            {"proposals": []},
            {"ranking": {"new": [], "gem": ranking, "classic": []}},
        ])
        engine, _, _ = make_engine(base, llm, tmdb=tmdb, config=cfg)
        seed_film(base)
        return {i["title"]: i for i in engine.refresh()["items"]}

    first = run(tmp_path / "a", [
        {"id": 101, "reason": "alpha first"},
        {"id": 102, "reason": "beta second"},
    ])
    second = run(tmp_path / "b", [
        {"id": 102, "reason": "beta first"},
        {"id": 101, "reason": "alpha second"},
    ])
    assert set(first) == set(second) == {"Alpha", "Beta"}
    for title in first:
        assert first[title]["score"] == second[title]["score"]
        assert first[title]["pool_score"] == second[title]["pool_score"]
        assert first[title]["ranker_fit"] is None
    assert first["Alpha"]["reason"] == "alpha first"
    assert second["Alpha"]["reason"] == "alpha second"
    assert first["Beta"]["reason"] == "beta second"
    assert second["Beta"]["reason"] == "beta first"


def test_deepseek_ranking_failure_keeps_scored_cards_with_code_reasons(tmp_path: Path):
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    llm = FakeLLM([{"proposals": []}, DeepSeekError("ranking down")])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=setup_tmdb(), config=cfg)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] == "AI ranking unavailable: ranked by taste only."
    assert batch_stats(result)["degraded"] is True
    items = result["items"]
    assert {i["title"] for i in items} == {"Alpha", "Beta"}
    for item in items:
        assert item["reason"] == "Directed by Dir · crime, drama"
        assert item["score"] == round(item["pool_score"], 1)
        assert item["ranker_fit"] is None


def test_refill_scores_candidates_with_active_ranker_model(tmp_path: Path):
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [
            {"id": 101, "reason": "alpha reason"},
            {"id": 102, "reason": "beta reason"},
        ], "classic": []}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=setup_tmdb(), config=cfg)
    seed_film(tmp_path)
    model = store_ranker(tmp_path / "r.db", engine.now())
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] is None
    items = result["items"]
    assert {i["title"] for i in items} == {"Alpha", "Beta"}
    profile = Profile.from_films(engine._diary_films([]))
    booster = lgb.Booster(model_str=model)
    conn = db.connect(tmp_path / "r.db")
    try:
        metas = library.get_tmdb_meta(conn, [101, 102], None)
        neighbors = {tid: art.neighbors(conn, tid) for tid in (101, 102)}
        saved = {
            row["tmdb_id"]: row["ranker_fit"]
            for row in conn.execute(
                "SELECT i.ranker_fit, f.tmdb_id FROM recommendation_item i "
                "JOIN film f ON f.id = i.film_id"
            ).fetchall()
        }
    finally:
        conn.close()
    by_title = {"Alpha": 101, "Beta": 102}
    for item in items:
        tmdb_id = by_title[item["title"]]
        features = film_features(
            metas[tmdb_id], profile, neighbors[tmdb_id], this_year=2026
        )
        expected = round(100.0 * reco_ranker.predict(booster, [features])[0], 1)
        assert item["pool_score"] == expected
        assert item["ranker_fit"] == expected
        assert item["score"] == expected
        assert saved[tmdb_id] == expected


def test_ranker_profile_ignores_want_films(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    store_ranker(tmp_path / "r.db", engine.now())

    def meta(tmdb_id: int) -> library.FilmMeta:
        return library.FilmMeta(tmdb_id, (), (), (), ("Drama",), "1990-01-01", 7.0, 500)

    watched = DiaryFilm(meta(1), 5.0, False)
    want = DiaryFilm(meta(501), None, True, title="Wanted", want=True)
    # The wanted film's label would change the profile if it were not filtered out.
    assert Profile.from_films([watched, want]).positive != Profile.from_films([watched]).positive
    candidates = [meta(101)]
    without_want = engine._ranker([watched])(candidates)
    with_want = engine._ranker([watched, want])(candidates)
    assert with_want == without_want


def test_zero_picks_fails_with_drop_counts(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = [
        add_movie(tmdb, 301, "Gem A", 1999, votes=500, release_date="1999-01-01"),
        add_movie(tmdb, 302, "Gem B", 2000, votes=600, release_date="2000-01-01"),
    ]
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(
        (301, "Gem A", 1999, ()),
        (302, "Gem B", 2000, ()),
    ))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 301, "reason": "a"}, {"id": 302, "reason": "b"}]}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    with pytest.raises(ValueError) as exc:
        engine.refresh()
    assert "no recommendations could be resolved (" in str(exc.value)
    assert "unavailable=2" in str(exc.value)
    latest = engine.latest()
    assert latest["status"] == "failed"
    assert "unavailable=2" in latest["error"]
    conn = db.connect(tmp_path / "r.db")
    row = conn.execute(
        "SELECT stats FROM recommendation_batch WHERE status = 'failed' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    conn.close()
    failed_stats = json.loads(row["stats"])
    assert failed_stats["drops"]["unavailable"] == 2


def test_unavailable_pick_is_replaced_from_slot_shortlist(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = [
        add_movie(tmdb, 301, "Best Gem", 1999, votes=500, release_date="1999-01-01"),
        add_movie(tmdb, 302, "Backup Gem", 2000, votes=600, release_date="2000-01-01"),
    ]
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(
        (301, "Best Gem", 1999, ()),
        (302, "Backup Gem", 2000, (TUBI,)),
    ))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 301, "reason": "best"}, {"id": 302, "reason": "backup"}]}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Backup Gem"]
    stats = batch_stats(result)
    assert stats["drops"]["unavailable"] == 1
    assert stats["slots"] == {"new": 0, "gem": 1, "classic": 0}


def test_justwatch_resolving_to_excluded_film_is_not_picked(tmp_path: Path):
    tmdb = setup_tmdb()
    jw = FakeJustWatch(jw_hits(
        (103, "Alpha", 2000, (TUBI,)),
        (102, "Beta", 2001, (TUBI,)),
    ))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}, {"id": 102, "reason": "other"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw)
    seed_film(tmp_path)
    seed_film(tmp_path, 103, "Other", 1999, None, seen=True)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Beta"]
    assert batch_stats(result)["drops"]["excluded"] == 1


def test_candidate_missing_metadata_counts_as_unresolved(tmp_path: Path):
    tmdb = setup_tmdb()
    tmdb.recs[1].append(TmdbMovie(999, "Ghost", 2000, 7.0, 600))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert batch_stats(result)["drops"]["unresolved"] == 1


def test_prompts_carry_no_exclusion_list(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha", "year": 2000, "reason": "fits"}]},
        {"ranking": {"gem": [{"id": 101, "reason": "great"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm)
    seed_film(tmp_path)
    seed_film(tmp_path, 103, "Forbidden Film", 1999, None, seen=True)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert len(llm.calls) == 2
    for system, user in llm.calls:
        assert "forbidden film" not in system.casefold()
        assert "forbidden film" not in user.casefold()
        assert "Do not" not in system and "Do not" not in user


def test_tmdb_unavailable_fails_batch(tmp_path: Path):
    tmdb = setup_tmdb()
    tmdb.fail = True
    llm = FakeLLM([])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    with pytest.raises(ValueError, match="TMDB unavailable: cannot refill the pool"):
        engine.refresh()
    latest = engine.latest()
    assert latest["status"] == "failed"
    assert latest["error"] == "TMDB unavailable: cannot refill the pool"
    assert llm.calls == []


def test_empty_history_fails_with_plain_instruction(tmp_path: Path):
    tmdb = setup_tmdb()
    llm = FakeLLM([])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    # No seed_film(): the library has no 5-star ratings, so there is nothing to recommend from.
    with pytest.raises(ValueError, match="Rate a few films first"):
        engine.refresh()
    latest = engine.latest()
    assert latest["status"] == "failed"
    assert latest["error"] == "Rate a few films first"


def test_proposal_resolution_sources_and_drop_counting(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    alpha = add_movie(tmdb, 101, "Alpha", 2000, votes=600)
    gamma = add_movie(tmdb, 401, "Gamma", 1998, votes=600)
    tmdb.recs[1] = [alpha]
    tmdb.search_results["Alpha"] = [alpha]
    tmdb.search_results["Gamma"] = [gamma]
    tmdb.search_results["Forbidden Film"] = [TmdbMovie(103, "Forbidden Film", 1999, 7.0, 600)]
    llm = FakeLLM([
        {"proposals": [
            {"title": "Gamma", "year": 1998, "reason": "deep cut"},
            {"title": "Alpha", "year": 2000, "reason": "strong fit"},
            {"title": "Gamma", "year": 1998, "reason": "again"},
            {"title": "Nowhere", "year": 1970, "reason": "unknown"},
            {"title": "Forbidden Film", "year": 1999, "reason": "excluded"},
        ]},
        {"ranking": {"gem": [{"id": 101, "reason": "fit"}, {"id": 401, "reason": "cut"}]}},
    ])
    jw = FakeJustWatch(jw_hits(
        (101, "Alpha", 2000, (TUBI,)),
        (401, "Gamma", 1998, (TUBI,)),
    ))
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    seed_film(tmp_path, 103, "Forbidden Film", 1999, None, seen=True)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    sources = {i["title"]: i["source"] for i in result["items"]}
    assert sources == {"Alpha": "both", "Gamma": "llm"}
    assert {i["title"]: i["reason"] for i in result["items"]} == {"Alpha": "fit", "Gamma": "cut"}
    drops = batch_stats(result)["drops"]
    assert drops["duplicate"] == 1
    assert drops["unresolved"] == 1
    assert drops["excluded"] == 1


def test_healthy_tmdb_empty_candidates_builds_from_proposals(tmp_path: Path):
    tmdb = setup_tmdb()
    tmdb.recs[1] = []
    llm = FakeLLM([
        {"proposals": [{"title": "Alpha (2000)", "reason": "fits"}]},
        {"ranking": {"gem": [{"id": 101, "reason": "great"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert result["batch"]["note"] is None
    assert [(i["title"], i["source"]) for i in result["items"]] == [("Alpha", "llm")]


def test_seen_candidate_tmdb_id_in_diary_is_never_persisted(tmp_path: Path):
    tmdb = setup_tmdb(include_watched=True)
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "pool match"}, {"id": 102, "reason": "other"}]}},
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


def test_profile_appends_taste_summary_from_config(tmp_path: Path):
    cfg = RecommendConfig(taste_summary="Loves westerns.")
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), config=cfg)
    assert "Loves westerns." in engine._build_profile().splitlines()


def test_profile_omits_taste_summary_when_unset(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    assert not any("Taste summary:" in line for line in engine._build_profile().splitlines())


def test_failed_refresh_keeps_previous_ok_batch(tmp_path: Path):
    tmdb = setup_tmdb()
    llm1 = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm1, tmdb=tmdb)
    seed_film(tmp_path)
    first = engine.refresh()
    ok_id = first["batch"]["id"]
    assert first["batch"]["note"] is None

    tmdb.fail = True
    llm2 = FakeLLM([])
    engine2, _, _ = make_engine(tmp_path, llm2, tmdb=tmdb)
    with pytest.raises(ValueError):
        engine2.refresh()
    latest = engine2.latest()
    assert latest["batch"]["id"] == ok_id
    assert latest["batch"]["status"] == "ok"
    assert latest["batch"]["note"] is None
    assert latest["last_error"] == "TMDB unavailable: cannot refill the pool"


def test_feedback_not_seen_moves_to_maybe_later_and_excludes_next_refresh(tmp_path: Path):
    tmdb = setup_tmdb()
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}, {"id": 102, "reason": "other"}]}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb)
    seed_film(tmp_path)
    batch = engine.refresh()
    item_id = batch["items"][0]["id"]
    engine.feedback(item_id, "not_seen")
    latest = engine.latest()
    assert "Alpha" not in [i["title"] for i in latest["items"]]
    assert [i["title"] for i in latest["maybe_later"]] == ["Alpha"]

    llm2 = FakeLLM([
        {"proposals": []},
        {"ranking": {}},
    ])
    engine2, _, _ = make_engine(
        tmp_path, llm2, tmdb=tmdb, justwatch=FakeJustWatch({})
    )
    refreshed = engine2.refresh()
    assert "Alpha" not in [i["title"] for i in refreshed["items"]]
    for _system, user in llm2.calls:
        assert "Alpha" not in user


def test_feedback_seen_saves_to_diary_without_posting(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}]}},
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
    assert "Alpha" not in [i["title"] for i in latest["items"]]


def test_feedback_seen_without_letterboxd_slug_stays_pending(tmp_path: Path):
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "fits"}]}},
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
    assert "Alpha" not in [i["title"] for i in latest["items"]]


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


def test_latest_reports_when_the_running_batch_started(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    engine.now = lambda: "2026-12-19T05:10:00+00:00"
    engine.start_refresh()
    engine.now = lambda: "2026-12-19T05:10:12+00:00"
    latest = engine.latest()
    assert latest["status"] == "running"
    assert latest["running_since"] == "2026-12-19T05:10:00+00:00"
    engine.now = lambda: "2026-12-19T05:26:01+00:00"
    assert engine.latest()["running_since"] is None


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


def test_failed_refresh_writes_no_shown_exclusions(tmp_path: Path, monkeypatch):
    tmdb = setup_tmdb()
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "a"}, {"id": 102, "reason": "b"}]}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=2, pool_floor=2,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, config=cfg)
    seed_film(tmp_path)
    real = library.finish_recommendation_batch

    def flaky(conn, batch_id, status, *args, **kwargs):
        if status == "ok":
            raise RuntimeError("persist boom")
        return real(conn, batch_id, status, *args, **kwargs)

    monkeypatch.setattr(library, "finish_recommendation_batch", flaky)
    with pytest.raises(RuntimeError, match="persist boom"):
        engine.refresh()
    conn = db.connect(tmp_path / "r.db")
    try:
        items = conn.execute("SELECT COUNT(*) AS n FROM recommendation_item").fetchone()["n"]
        shown = conn.execute(
            "SELECT COUNT(*) AS n FROM recommendation_exclusion WHERE kind = 'shown'"
        ).fetchone()["n"]
        batch = library.latest_recommendation_batch(conn)
    finally:
        conn.close()
    assert items == 0
    assert shown == 0
    assert batch["status"] == "failed"
    assert "persist boom" in batch["error"]


def test_latest_does_not_write_without_running_batch(tmp_path: Path, monkeypatch):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    called = []
    monkeypatch.setattr(
        library, "fail_stale_recommendation_batches", lambda *a: called.append(a) or 0
    )
    engine.latest()
    assert called == []


def test_candidates_resolving_to_same_justwatch_film_are_deduplicated(tmp_path: Path):
    tmdb = setup_tmdb()
    jw = FakeJustWatch({
        "alpha": (SearchHit("Alpha", 2000, None, 101, "tm-1"), (TUBI,)),
        "beta": (SearchHit("Beta", 2001, None, 101, "tm-1"), (TUBI,)),
    })
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [{"id": 101, "reason": "a"}, {"id": 102, "reason": "b"}]}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert [i["title"] for i in result["items"]] == ["Alpha"]
    assert batch_stats(result)["drops"]["duplicate"] == 1


class _ConnectionSpy:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        return self._inner.execute(sql, params)

    def __enter__(self):
        self._inner.__enter__()
        return self

    def __exit__(self, *exc):
        return self._inner.__exit__(*exc)

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.mark.parametrize("count", [1, 3])
def test_persist_batches_item_and_exclusion_inserts(tmp_path: Path, monkeypatch, count: int):
    tmdb = setup_tmdb()
    gamma = add_movie(tmdb, 301, "Gamma", 1998, votes=600, release_date="1998-01-01")
    tmdb.recs[1].append(gamma)
    jw = FakeJustWatch(default_hits() | jw_hits((301, "Gamma", 1998, (TUBI,))))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"gem": [
            {"id": 101, "reason": "a"},
            {"id": 102, "reason": "b"},
            {"id": 301, "reason": "c"},
        ]}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=count, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=count, pool_floor=count,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    spies: list[_ConnectionSpy] = []
    real_connect = db.connect

    def spy_connect(*args, **kwargs):
        spy = _ConnectionSpy(real_connect(*args, **kwargs))
        spies.append(spy)
        return spy

    monkeypatch.setattr(db, "connect", spy_connect)
    result = engine.refresh()
    assert result["batch"]["status"] == "ok"
    assert len(result["items"]) == count
    final = next(
        spy.statements
        for spy in spies
        if any(
            "UPDATE recommendation_batch SET status = ?, error = ?, note = ?" in sql
            for sql in spy.statements
        )
    )
    assert len(final) == 4
    item_inserts = [sql for sql in final if "INSERT INTO recommendation_item" in sql]
    exclusion_inserts = [sql for sql in final if "INSERT INTO recommendation_exclusion" in sql]
    pool_deletes = [sql for sql in final if "DELETE FROM recommendation_pool" in sql]
    assert len(item_inserts) == 1
    assert item_inserts[0].count("?") == 17 * count
    assert len(exclusion_inserts) == 1
    assert exclusion_inserts[0].count("?") == 4 * count
    assert len(pool_deletes) == 1
    assert pool_deletes[0].count("?") == count


def test_abandoned_film_counts_against_its_features(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))  # setup_tmdb() has details for TMDB id 1
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = identity.find_or_create(conn, title="Seed", year=1990, tmdb_id=1)
        diary_entry.insert(
            conn, film, LogRequest(watched_date=date(2026, 12, 2), rating=5.0, tags=("abandoned",)), origin="app"
        )
    conn.close()
    [quit_] = engine._diary_films([])
    assert quit_.abandoned is True
    assert build_weights([quit_]).keywords  # every keyword of the film now weighs -3
    assert set(build_weights([quit_]).keywords.values()) == {-3.0}


def test_want_it_film_is_a_labelled_candidate_and_taste_input(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    wanted = add_movie(tmdb, 501, "Wanted", 1985, votes=900, release_date="1985-01-01")
    tmdb.recs[1] = []
    jw = FakeJustWatch(jw_hits((501, "Wanted", 1985, (TUBI,))))
    llm = FakeLLM([{"proposals": []}, {"ranking": {"new": [], "gem": [{"id": 501, "reason": "fits"}], "classic": []}}])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = identity.find_or_create(conn, title="Wanted", year=1985, tmdb_id=501)
        library.record_session_answer(conn, film, "want", "2026-12-01T00:00:00+00:00")
        wants = library.want_films(conn)
    conn.close()
    assert any(
        f.meta.tmdb_id == 501 and f.liked and f.rating is None and f.want
        for f in engine._diary_films(wants)
    )
    [item] = engine.refresh()["items"]
    assert item["title"] == wanted.title
    assert item["reason"] == "On your Watchlist · fits"


def test_want_playlist_film_is_labelled_with_its_playlist(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    add_movie(tmdb, 502, "Deep Cut", 1988, votes=900, release_date="1988-01-01")
    tmdb.recs[1] = []
    jw = FakeJustWatch(jw_hits((502, "Deep Cut", 1988, (TUBI,))))
    llm = FakeLLM([{"proposals": []}, {"ranking": {"new": [], "gem": [{"id": 502, "reason": "fits"}], "classic": []}}])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = identity.find_or_create(conn, title="Deep Cut", year=1988, tmdb_id=502)
        library.add_playlist_entry(conn, library.local_playlist_id(conn, "Fantasia picks"), film, "2026-12-01T00:00:00+00:00")
    conn.close()
    [item] = engine.refresh()["items"]
    assert item["reason"] == "From Fantasia picks · fits"


def test_obscure_want_playlist_film_is_a_candidate(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    add_movie(tmdb, 503, "Obscure Cut", 1988, votes=20, release_date="1988-01-01")
    tmdb.recs[1] = []
    jw = FakeJustWatch(jw_hits((503, "Obscure Cut", 1988, (TUBI,))))
    llm = FakeLLM([{"proposals": []}, {"ranking": {"new": [], "gem": [{"id": 503, "reason": "fits"}], "classic": []}}])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = identity.find_or_create(conn, title="Obscure Cut", year=1988, tmdb_id=503)
        library.add_playlist_entry(conn, library.local_playlist_id(conn, "Fantasia picks"), film, "2026-12-01T00:00:00+00:00")
    conn.close()
    result = engine.refresh()
    [item] = result["items"]
    assert (item["title"], item["slot"]) == ("Obscure Cut", "gem")


def test_want_it_film_is_not_a_love_seed(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000, directors=((10, "Other"),))
    wanted = add_movie(tmdb, 501, "Wanted", 1985, votes=900, directors=((11, "Fav Director"),))
    rec = add_movie(tmdb, 301, "Loved Rec", 1999, votes=500)
    tmdb.recs[501] = [rec]
    jw = FakeJustWatch(jw_hits(
        (501, "Wanted", 1985, (TUBI,)),
        (301, "Loved Rec", 1999, (TUBI,)),
    ))
    llm = FakeLLM([{"proposals": []}, {"ranking": {"new": [], "gem": [{"id": 501, "reason": "fits"}], "classic": []}}])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=("Fav Director",), cooldown_days=30,
        chunk_size=1, pool_floor=1,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film = identity.find_or_create(conn, title=wanted.title, year=wanted.year, tmdb_id=501)
        library.record_session_answer(conn, film, "want", "2026-12-01T00:00:00+00:00")
    conn.close()
    [item] = engine.refresh()["items"]
    assert item["title"] == wanted.title
    assert item["reason"] == "On your Watchlist · fits"
    assert "Loved Rec" not in llm.calls[1][1]


NETFLIX = StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1")


def test_refill_lists_services_in_ranked_order(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    movie = add_movie(tmdb, 300, "Pool Film", 1995, votes=600)
    tmdb.recs[1] = [movie]
    prime = StreamOffer("amazonprimevideo", "Amazon Prime Video", "https://app.primevideo.com/detail?gti=x")
    jw = FakeJustWatch(jw_hits((300, "Pool Film", 1995, (prime, TUBI))))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 300, "reason": "pool fit"}], "classic": []}},
    ])
    cfg = RecommendConfig(slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30)
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    conn = db.connect(tmp_path / "r.db")
    try:
        with conn:
            library.set_subscribed(conn, ["tubi", "prime"])
    finally:
        conn.close()
    seed_film(tmp_path)
    engine._refill()
    conn = db.connect(tmp_path / "r.db")
    try:
        [row] = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert row["available"] == "Tubi, Prime Video"


def test_refill_banks_available_candidates(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = []
    specs = []
    for i in range(12):
        tmdb_id = 300 + i
        title = f"Pool Film {i}"
        movie = add_movie(tmdb, tmdb_id, title, 1995 + (i % 5), votes=600)
        recs.append(movie)
        offer = TUBI if i % 2 == 0 else NETFLIX
        specs.append((tmdb_id, title, movie.year, (offer,)))
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(*specs))
    tubi_ids = [300 + i for i in range(0, 12, 2)]
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": i, "reason": "pool fit"} for i in tubi_ids], "classic": []}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=5, slot_classic=0, favourite_directors=(), cooldown_days=30
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert {r["tmdb_id"] for r in rows} == set(tubi_ids)
    for row in rows:
        assert row["available"] == "Tubi"
        assert row["reason"] == "pool fit"
        assert row["gathered_at"] == "2026-12-20T12:00:00+00:00"
    assert len(jw.search_calls) <= cfg.refill_budget


def test_refill_fetches_poster_for_banked_films(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    movie = add_movie(tmdb, 301, "Pool Film", 1999, votes=600, poster_url="https://img.example/p.jpg")
    tmdb.recs[1] = [movie]
    jw = FakeJustWatch(jw_hits((301, "Pool Film", 1999, (TUBI,))))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 301, "reason": "pool fit"}], "classic": []}},
    ])
    cfg = RecommendConfig(slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30)
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    conn = db.connect(tmp_path / "r.db")
    try:
        film = library.get_film_by_tmdb(conn, 301)
        assert film is not None
        assert film["poster_url"] == "https://img.example/p.jpg"
    finally:
        conn.close()


def test_refill_reuses_cached_justwatch_offers(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    tmdb.recs[1] = [add_movie(tmdb, 301, "Cached Film", 1999, votes=600)]
    jw = FakeJustWatch({})
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 301, "reason": "cached"}], "classic": []}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        film_id = identity.find_or_create(
            conn, title="Cached Film", year=1999, tmdb_id=301, justwatch_id="jw-cached"
        )
        offers.store(conn, "jw-cached", [
            StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
        ], "2026-12-20T12:00:00+00:00")
    conn.close()
    engine._refill()
    assert "Cached Film" not in jw.search_calls
    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert len(rows) == 1
    assert rows[0]["available"] == "Tubi"
    assert rows[0]["reason"] == "cached"


def test_refill_banks_a_neighbour_of_a_positive_film(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[10] = make_details(10, "Liked", 1990, votes=1000)
    add_movie(tmdb, 500, "Crowd Pick", 1995, votes=600, release_date="1995-01-01")
    jw = FakeJustWatch(jw_hits((500, "Crowd Pick", 1995, (TUBI,))))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 500, "reason": "neighbour fit"}], "classic": []}},
    ])
    neighbors = FakeNeighbors({10: NeighborSet([(500, 0.9)], [])})
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, neighbors=neighbors)
    seed_film(tmp_path, 10, "Liked", 1990, 4.0)
    engine._refill()

    assert neighbors.calls == [10]
    assert "Crowd Pick" in jw.search_calls
    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert [row["tmdb_id"] for row in rows] == [500]
    assert rows[0]["title"] == "Crowd Pick"
    assert rows[0]["year"] == 1995


def test_refill_rotates_neighbour_seeds(tmp_path: Path):
    tmdb = StubTmdb()
    ids = list(range(100, 130))
    for tmdb_id in ids:
        add_movie(tmdb, tmdb_id, f"Positive {tmdb_id}", 1990, votes=1000)
    llm = FakeLLM([{"proposals": []}, {"proposals": []}])
    neighbors = FakeNeighbors({})
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, neighbors=neighbors)
    for tmdb_id in ids:
        seed_film(tmp_path, tmdb_id, f"Positive {tmdb_id}", 1990, 4.0)

    engine._refill()
    first = list(neighbors.calls)
    neighbors.calls.clear()
    engine._refill()
    second = list(neighbors.calls)

    assert len(first) == NEIGHBOUR_SEEDS
    assert len(second) == NEIGHBOUR_SEEDS
    assert not set(first) & set(second)
    assert set(first) | set(second) <= set(ids)


def test_excluded_neighbour_is_logged_and_dropped(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[10] = make_details(10, "Liked", 1990, votes=1000)
    tmdb.movies[500] = make_details(500, "Seen Neighbour", 1995, votes=600)
    llm = FakeLLM([{"proposals": []}])
    neighbors = FakeNeighbors({
        10: NeighborSet([(500, 0.9)], []),
        500: NeighborSet([], []),
    })
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, neighbors=neighbors)
    seed_film(tmp_path, 10, "Liked", 1990, 4.0)
    seed_film(tmp_path, 500, "Seen Neighbour", 1995, 4.0)
    engine._refill()

    conn = db.connect(tmp_path / "r.db")
    try:
        assert 500 in library.refill_candidates(conn)[-1]
        assert library.pool_films(conn, "2000-01-01") == []
    finally:
        conn.close()
    assert engine._last_stats["drops"]["excluded"] >= 1


def test_no_neighbors_keeps_v2_behaviour(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    movie = add_movie(tmdb, 300, "Pool Film", 1995, votes=600)
    tmdb.recs[1] = [movie]
    jw = FakeJustWatch(jw_hits((300, "Pool Film", 1995, (TUBI,))))
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 300, "reason": "pool fit"}], "classic": []}},
    ])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw)
    seed_film(tmp_path)
    engine._refill()

    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert engine.neighbors is None
    assert [row["tmdb_id"] for row in rows] == [300]


def test_refill_budget_gates_neighbour_title_fill(tmp_path: Path):
    class RecordingTmdb(StubTmdb):
        def __init__(self) -> None:
            super().__init__()
            self.detail_ids: list[int] = []

        def details(self, tmdb_id: int):
            self.detail_ids.append(tmdb_id)
            return super().details(tmdb_id)

    tmdb = RecordingTmdb()
    tmdb.movies[10] = make_details(10, "Liked", 1990, votes=1000)
    add_movie(tmdb, 501, "Neighbour A", 1995, votes=600)
    add_movie(tmdb, 502, "Neighbour B", 1995, votes=600)
    llm = FakeLLM([{"proposals": []}])
    neighbors = FakeNeighbors({10: NeighborSet([(501, 0.9), (502, 0.8)], [])})
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, favourite_directors=(), cooldown_days=30,
        chunk_size=1, pool_floor=1, refill_budget=1,
    )
    engine, _, _ = make_engine(
        tmp_path, llm, tmdb=tmdb, justwatch=FakeJustWatch({}), config=cfg, neighbors=neighbors
    )
    seed_film(tmp_path, 10, "Liked", 1990, 4.0)
    engine._refill()

    # One details call each from _fill_meta; only the budgeted candidate gets a title fill.
    counts = sorted(tmdb.detail_ids.count(tmdb_id) for tmdb_id in (501, 502))
    assert counts == [1, 2]


def bank_pool(
    tmp_path: Path,
    engine: RecommendationEngine,
    count: int,
    *,
    slots: list[str] | None = None,
    start_id: int = 1000,
) -> list[int]:
    now = engine.now()
    conn = db.connect(tmp_path / "r.db")
    try:
        with conn:
            rows = []
            metas = []
            for i in range(count):
                tmdb_id = start_id + i
                title = f"Pool {i}"
                slot = slots[i] if slots is not None else "gem"
                film_id = identity.find_or_create(conn, title=title, year=1995, tmdb_id=tmdb_id)
                metas.append(
                    library.FilmMeta(tmdb_id, (), (), (), (), "1995-01-01", 7.5, 600)
                )
                rows.append(
                    library.PoolRow(
                        film_id=film_id,
                        tmdb_id=tmdb_id,
                        title=title,
                        year=1995,
                        slot=slot,
                        source="tmdb",
                        taste_score=80.0,
                        code_score=80.0 - i,
                        reason=f"reason {i}",
                        available="Tubi",
                        gathered_at=now,
                    )
                )
            library.bank_pool_films(conn, rows)
            library.put_tmdb_meta(conn, metas, now)
    finally:
        conn.close()
    return [start_id + i for i in range(count)]


def test_queue_size_in_latest(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    bank_pool(tmp_path, engine, 4)
    latest = engine.latest()
    assert latest["status"] is None
    assert latest["items"] == []
    assert latest["queue_size"] == 4


def test_chunk_never_surfaces_below_ten(tmp_path: Path, monkeypatch):
    cfg = RecommendConfig(favourite_directors=())
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), config=cfg)
    bank_pool(
        tmp_path,
        engine,
        9,
        slots=["new"] * 3 + ["gem"] * 5 + ["classic"] * 1,
    )
    conn = db.connect(tmp_path / "r.db")
    with conn:
        batch_id = library.create_recommendation_batch(conn, engine.now(), cfg.model)
        library.finish_recommendation_batch(conn, batch_id, "ok")
    conn.close()

    assert engine._surface() is None
    started = threading.Event()
    release = threading.Event()

    def fake_pipeline(batch_id: int, *, return_undrained: bool) -> None:
        assert return_undrained is False
        started.set()
        release.wait(5)

    monkeypatch.setattr(engine, "_run_pipeline", fake_pipeline)
    latest = engine.latest()
    assert latest["status"] == "running"
    assert latest["items"] == []
    assert started.wait(5)
    assert not release.is_set()
    release.set()
    conn = db.connect(tmp_path / "r.db")
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM recommendation_item").fetchone()["n"] == 0
        assert library.pool_count(conn) == 9
    finally:
        conn.close()


def test_previous_failed_attempt_does_not_block_auto_surface(tmp_path: Path):
    cfg = RecommendConfig(favourite_directors=())
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), config=cfg)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        ok_id = library.create_recommendation_batch(conn, engine.now(), cfg.model)
        library.finish_recommendation_batch(conn, ok_id, "ok")
        failed_id = library.create_recommendation_batch(conn, engine.now(), cfg.model)
        library.finish_recommendation_batch(conn, failed_id, "failed", "refill boom")
    conn.close()
    bank_pool(
        tmp_path,
        engine,
        10,
        slots=["new"] * 3 + ["gem"] * 5 + ["classic"] * 2,
    )

    latest = engine.latest()
    assert latest["status"] == "ok"
    assert latest["batch"]["id"] not in (ok_id, failed_id)
    assert latest["batch"]["status"] == "ok"
    assert len(latest["items"]) == 10
    assert latest["queue_size"] == 0


def test_drained_chunk_auto_surfaces_next_chunk(tmp_path: Path):
    cfg = RecommendConfig(favourite_directors=())
    engine, _, jw = make_engine(tmp_path, FakeLLM([]), config=cfg)
    bank_pool(
        tmp_path,
        engine,
        20,
        slots=["new"] * 6 + ["gem"] * 10 + ["classic"] * 4,
    )
    assert engine.latest()["queue_size"] == 20

    first_id = engine._surface()
    assert first_id is not None
    first = engine.latest()
    assert first["batch"]["id"] == first_id
    assert len(first["items"]) == 10
    assert Counter(i["slot"] for i in first["items"]) == {"new": 6, "gem": 4}
    assert first["queue_size"] == 10
    first_film_ids = {i["film_id"] for i in first["items"]}
    conn = db.connect(tmp_path / "r.db")
    try:
        shown = conn.execute(
            "SELECT expires_at FROM recommendation_exclusion WHERE kind = 'shown'"
        ).fetchall()
    finally:
        conn.close()
    assert {r["expires_at"] for r in shown} == {engine._future(cfg.shown_ttl_days)}

    for item in first["items"]:
        engine.feedback(item["id"], "dismissed")
    second = engine.latest()
    assert second["batch"]["id"] != first_id
    assert len(second["items"]) == 10
    assert Counter(i["slot"] for i in second["items"]) == {"gem": 6, "classic": 4}
    assert {i["film_id"] for i in second["items"]}.isdisjoint(first_film_ids)
    assert second["queue_size"] == 0
    assert engine.llm.calls == []
    assert jw.search_calls == []


def test_manual_refresh_does_not_rebank_dismissed_items(tmp_path: Path):
    cfg = RecommendConfig(favourite_directors=())
    tmdb = setup_tmdb()
    tmdb.recs[1] = []
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), tmdb=tmdb, config=cfg)
    seed_film(tmp_path)
    bank_pool(
        tmp_path,
        engine,
        20,
        slots=["new"] * 6 + ["gem"] * 10 + ["classic"] * 4,
    )
    assert engine._surface() is not None
    items = engine.latest()["items"]
    dismissed_ids = {i["film_id"] for i in items[:7]}
    undrained_ids = {i["film_id"] for i in items[7:]}
    for item in items[:7]:
        engine.feedback(item["id"], "dismissed")

    engine._return_undrained_to_pool()
    conn = db.connect(tmp_path / "r.db")
    try:
        pool_ids = library.pool_film_ids(conn)
    finally:
        conn.close()
    assert undrained_ids <= pool_ids
    assert dismissed_ids.isdisjoint(pool_ids)


def test_manual_refresh_returns_undrained_to_pool(tmp_path: Path):
    cfg = RecommendConfig(favourite_directors=())
    tmdb = setup_tmdb()
    tmdb.recs[1] = []
    llm = FakeLLM([{"proposals": []}])
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, config=cfg)
    seed_film(tmp_path)
    bank_pool(
        tmp_path,
        engine,
        20,
        slots=["new"] * 6 + ["gem"] * 10 + ["classic"] * 4,
    )
    first_id = engine._surface()
    assert first_id is not None
    items = engine.latest()["items"]
    assert len(items) == 10
    dismissed_ids = {i["film_id"] for i in items[:7]}
    undrained_ids = {i["film_id"] for i in items[7:]}
    for item in items[:7]:
        engine.feedback(item["id"], "dismissed")

    fresh = engine.refresh()
    assert fresh["batch"]["id"] != first_id
    assert fresh["batch"]["status"] == "ok"
    assert len(fresh["items"]) == 10
    fresh_ids = {i["film_id"] for i in fresh["items"]}
    conn = db.connect(tmp_path / "r.db")
    try:
        pool_ids = library.pool_film_ids(conn)
    finally:
        conn.close()
    assert undrained_ids <= (fresh_ids | pool_ids)
    assert undrained_ids & fresh_ids
    assert dismissed_ids.isdisjoint(fresh_ids)


def test_refill_releases_write_lock_before_next_justwatch_search(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    tmdb.recs[1] = [
        add_movie(tmdb, 500, "Lock A", 1995, votes=600),
        add_movie(tmdb, 501, "Lock B", 1996, votes=600),
    ]
    lock_attempts: list[bool] = []

    class LockCheckingJustWatch(FakeJustWatch):
        def search(self, query: str):
            if query == "Lock B":
                conn = sqlite3.connect(tmp_path / "r.db", timeout=0, isolation_level=None)
                try:
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("ROLLBACK")
                    lock_attempts.append(True)
                except sqlite3.OperationalError:
                    lock_attempts.append(False)
                finally:
                    conn.close()
            return super().search(query)

    jw = LockCheckingJustWatch(
        jw_hits(
            (500, "Lock A", 1995, (NETFLIX,)),
            (501, "Lock B", 1996, (TUBI,)),
        )
    )
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {"new": [], "gem": [{"id": 501, "reason": "ok"}], "classic": []}},
    ])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=2, slot_classic=0, favourite_directors=(), cooldown_days=30
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    assert lock_attempts == [True]


def test_cached_tmdb_miss_skips_second_search(tmp_path: Path):
    class RecordingTmdb(StubTmdb):
        def __init__(self) -> None:
            super().__init__()
            self.searches: list[str] = []

        def search(self, title: str, year: int | None):
            self.searches.append(title)
            return super().search(title, year)

    tmdb = RecordingTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    cfg = RecommendConfig(favourite_directors=())
    response = {"proposals": [{"title": "Missing Film", "year": 2000, "reason": "maybe"}]}
    engine, _, _ = make_engine(tmp_path, FakeLLM([response]), tmdb=tmdb, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    assert tmdb.searches.count("Missing Film") == 1
    conn = db.connect(tmp_path / "r.db")
    try:
        assert library.get_tmdb_miss(conn, "search:Missing Film:2000", "2000-01-01")
    finally:
        conn.close()

    engine.llm = FakeLLM([response])
    engine._refill()
    assert tmdb.searches.count("Missing Film") == 1
    assert engine._last_stats["drops"]["unresolved"] >= 1


def test_concurrent_drain_surfaces_only_once(tmp_path: Path, monkeypatch):
    cfg = RecommendConfig(favourite_directors=())
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), config=cfg)
    conn = db.connect(tmp_path / "r.db")
    with conn:
        ok_id = library.create_recommendation_batch(conn, engine.now(), cfg.model)
        library.finish_recommendation_batch(conn, ok_id, "ok")
    conn.close()
    bank_pool(
        tmp_path,
        engine,
        20,
        slots=["new"] * 6 + ["gem"] * 10 + ["classic"] * 4,
    )

    entered = threading.Event()
    release = threading.Event()
    calls: list[int | None] = []
    real_surface = engine._surface

    def guarded_surface(batch_id: int | None = None):
        calls.append(batch_id)
        if len(calls) == 1:
            entered.set()
            assert release.wait(5)
        return real_surface(batch_id)

    monkeypatch.setattr(engine, "_surface", guarded_surface)
    result: dict = {}

    def first_latest() -> None:
        result["latest"] = engine.latest()

    thread = threading.Thread(target=first_latest)
    thread.start()
    assert entered.wait(5)
    second = engine.latest()
    assert second["status"] == "running"
    assert second["items"] == []
    assert len(calls) == 1
    conn = db.connect(tmp_path / "r.db")
    try:
        assert library.pool_count(conn) == 20
    finally:
        conn.close()
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    assert result["latest"]["status"] == "ok"
    assert len(result["latest"]["items"]) == 10

    again = engine.latest()
    assert again["batch"]["id"] == result["latest"]["batch"]["id"]
    assert len(again["items"]) == 10
    assert len(calls) == 1


def test_refill_allocates_pool_target_per_slot(tmp_path: Path):
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = []
    specs = []
    for i in range(3):
        for base, title_prefix, year, votes, release in (
            (400, "Fresh", 2025, 300, "2025-02-01"),
            (410, "Gem", 1995, 600, "1995-01-01"),
            (420, "Classic", 1970, 6000, "1970-01-01"),
        ):
            tmdb_id = base + i
            title = f"{title_prefix} {i}"
            movie = add_movie(tmdb, tmdb_id, title, year, votes=votes, release_date=release)
            recs.append(movie)
            specs.append((tmdb_id, title, year, (TUBI,)))
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(*specs))
    all_ids = [m.tmdb_id for m in recs]
    llm = FakeLLM([
        {"proposals": []},
        {"ranking": {
            "new": [{"id": i, "reason": "new fit"} for i in all_ids if 400 <= i < 410],
            "gem": [{"id": i, "reason": "gem fit"} for i in all_ids if 410 <= i < 420],
            "classic": [{"id": i, "reason": "classic fit"} for i in all_ids if 420 <= i < 430],
        }},
    ])
    cfg = RecommendConfig(
        slot_new=1, slot_gem=1, slot_classic=1, pool_target=3, chunk_size=3,
        refill_budget=9, favourite_directors=(), cooldown_days=30,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert Counter(r["slot"] for r in rows) == {"new": 1, "gem": 1, "classic": 1}
    assert len(jw.search_calls) <= cfg.refill_budget


def test_refill_budget_skips_cached_unavailable_films(tmp_path: Path):
    """Known-unavailable top scorers come from cache and no longer eat the JustWatch budget."""
    tmdb = StubTmdb()
    tmdb.movies[1] = make_details(1, "Seed", 1990, votes=1000)
    recs = []
    specs = []
    for i in range(3):
        tmdb_id = 410 + i
        title = f"Gem {i}"
        recs.append(add_movie(tmdb, tmdb_id, title, 1995, votes=600, release_date="1995-01-01"))
        specs.append((tmdb_id, title, 1995, (TUBI,) if i == 2 else ()))
    tmdb.recs[1] = recs
    jw = FakeJustWatch(jw_hits(*specs))
    ranking = {"ranking": {"new": [], "gem": [{"id": 412, "reason": "fit"}], "classic": []}}
    llm = FakeLLM([{"proposals": []}, ranking, {"proposals": []}, ranking])
    cfg = RecommendConfig(
        slot_new=0, slot_gem=1, slot_classic=0, pool_target=1, chunk_size=1,
        refill_budget=2, favourite_directors=(), cooldown_days=30,
    )
    engine, _, _ = make_engine(tmp_path, llm, tmdb=tmdb, justwatch=jw, config=cfg)
    seed_film(tmp_path)
    engine._refill()
    engine._refill()
    conn = db.connect(tmp_path / "r.db")
    try:
        rows = library.pool_films(conn, "2000-01-01")
    finally:
        conn.close()
    assert [r["tmdb_id"] for r in rows] == [412]
    assert len(jw.search_calls) == 3
