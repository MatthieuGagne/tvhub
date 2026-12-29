from datetime import date

from stub_tmdb import StubTmdb
from tvhub.config import RecommendConfig
from tvhub.pools import build_pool, gather, gather_mood
from tvhub.reco.mood import MoodQuery
from tvhub.taste import Weights
from tvhub.text import plain
from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie


def seed(tmdb_id, title):
    return {"tmdb_id": tmdb_id, "title": title}


def setup() -> StubTmdb:
    t = StubTmdb()
    t.movies[1] = TmdbDetails(1, "Taxi Driver", 1976, 114, "Martin Scorsese", None, ((10, "Martin Scorsese"),), ((20, "Robert De Niro"),))
    t.movies[2] = TmdbDetails(2, "Raging Bull", 1980, 129, "Martin Scorsese", None, ((10, "Martin Scorsese"),), ((20, "Robert De Niro"),))
    america = TmdbMovie(100, "Once Upon a Time in America", 1984, 8.4, 6000)
    sequel = TmdbMovie(101, "Taxi Driver 2", 2030, 5.0, 50)
    t.recs[1] = [america, sequel]
    t.recs[2] = [america]
    t.top = [TmdbMovie(200, "12 Angry Men", 1957, 8.5, 9000), TmdbMovie(1, "Taxi Driver", 1976, 8.1, 12000)]
    t.by_person[10] = [TmdbMovie(300, "Shutter Island", 2010, 8.2, 25000), america]
    return t


def test_blend_ranks_shared_and_filters() -> None:
    pool = build_pool(setup(), [seed(1, "Taxi Driver"), seed(2, "Raging Bull")], excluded_tmdb={1, 2}, excluded_titles=set())
    ids = [c.tmdb_id for c in pool]
    assert ids[0] == 100                        # recommended by both seeds and acclaimed via Scorsese
    assert pool[0].origin == "both"
    assert 101 not in ids                       # below the For-you vote floor
    assert 1 not in ids                         # already seen
    assert {200, 300} <= set(ids)
    assert [c.rank for c in pool] == list(range(1, len(pool) + 1))


def test_excluded_titles_drop_candidates() -> None:
    pool = build_pool(setup(), [seed(1, "Taxi Driver")], excluded_tmdb={1}, excluded_titles={plain("12 Angry Men")})
    assert 200 not in [c.tmdb_id for c in pool]


def test_tmdb_failure_gives_none_pool() -> None:
    t = setup()
    t.fail = True
    assert build_pool(t, [seed(1, "Taxi Driver")], set(), set()) is None


def test_healthy_tmdb_with_no_candidates_gives_empty_pool() -> None:
    t = StubTmdb()
    t.movies[1] = TmdbDetails(1, "Seed", 1990, 100, "Dir", None, ((10, "Dir"),), ((20, "Actor"),))
    assert build_pool(t, [seed(1, "Seed")], set(), set()) == []


def test_failing_seed_is_skipped(caplog) -> None:
    t = setup()
    with caplog.at_level("WARNING", logger="tvhub.pools"):
        pool = build_pool(t, [seed(999, "Stale"), seed(1, "Taxi Driver")], {1}, set())
    assert pool is not None
    assert 100 in [c.tmdb_id for c in pool]
    assert "999" in caplog.text


def test_all_seeds_failing_gives_none_pool() -> None:
    t = setup()
    assert build_pool(t, [seed(999, "Stale")], set(), set()) is None


def test_gather_merges_sources_and_counts_exclusions():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None, directors=((7, "Dir"),))
    tmdb.recs[1] = [TmdbMovie(2, "Rec", 1991), TmdbMovie(3, "Seen", 1992)]
    tmdb.by_person[7] = [TmdbMovie(4, "ByDir", 1995, 7.5, 9000)]
    tmdb.by_keyword[50] = [TmdbMovie(5, "ByKw", 2025, 7.0, 80, "2025-03-01")]
    w = Weights(directors={}, cast={}, keywords={50: 1.5, 51: -1.0}, decades={})
    movies, excluded, _ = gather(tmdb, [{"tmdb_id": 1}], w, RecommendConfig(favourite_directors=()), date(2026, 12, 20), {3}, {})
    assert set(movies) == {2, 4, 5}
    assert excluded == {3}
    assert all(c["keyword_id"] != 51 for c in tmdb.keyword_calls)   # negative keywords never queried


def test_gather_returns_none_when_tmdb_down():
    tmdb = StubTmdb(); tmdb.fail = True
    assert gather(tmdb, [{"tmdb_id": 1}], Weights({}, {}, {}, {}), RecommendConfig(), date(2026, 12, 20), set(), {}) is None


def test_gather_queries_top_15_positive_keywords_for_gem_and_new_window():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None)
    weights = Weights(keywords={**{i: float(i) for i in range(1, 18)}, 99: -5.0, 100: 0.0})
    gather(tmdb, [{"tmdb_id": 1}], weights, RecommendConfig(favourite_directors=()), date(2026, 12, 20), set(), {})
    queried = {c["keyword_id"] for c in tmdb.keyword_calls}
    assert queried == set(range(3, 18))
    for kid in queried:
        calls = [c for c in tmdb.keyword_calls if c["keyword_id"] == kid]
        assert {"keyword_id": kid, "min_votes": 150, "released_after": None, "page": 1} in calls
        assert {"keyword_id": kid, "min_votes": 50, "released_after": "2024-12-20", "page": 1} in calls


def test_gather_new_window_cutoff_is_feb_29_safe():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None)
    gather(tmdb, [{"tmdb_id": 1}], Weights(keywords={50: 1.0}), RecommendConfig(favourite_directors=()), date(2028, 2, 29), set(), {})
    assert any(c["released_after"] == "2026-02-28" for c in tmdb.keyword_calls)


def test_gather_tags_loved_film_recommendations_with_director_not_filmography():
    tmdb = StubTmdb()
    tmdb.people["Fav Director"] = 42
    tmdb.by_person[42] = [TmdbMovie(6, "Own Film", 2001, 6.0, 60)]
    tmdb.recs[10] = [TmdbMovie(7, "Kindred", 1999), TmdbMovie(8, "Seen Kindred", 1998)]
    cfg = RecommendConfig(favourite_directors=("Fav Director",))
    movies, _, origin = gather(tmdb, [], Weights(), cfg, date(2026, 12, 20), {8}, [10])
    assert set(movies) == {7}
    assert origin == {7: 10}


def test_gather_requests_second_recommendation_page():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None, directors=((7, "Dir"),))
    tmdb.recs[1] = [TmdbMovie(2, "Page One", 1991)]
    tmdb.rec_pages[(1, 2)] = [TmdbMovie(3, "Page Two", 1992)]
    weights = Weights(directors={}, cast={}, keywords={}, decades={})
    movies, _, _ = gather(tmdb, [{"tmdb_id": 1}], weights, RecommendConfig(favourite_directors=()), date(2026, 12, 20), set(), {})
    assert (1, 2) in tmdb.rec_calls
    assert {2, 3} <= set(movies)


def test_gather_passes_page_to_discover_calls():
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None, directors=((7, "Dir"),))
    tmdb.by_person_pages[(7, 2)] = [TmdbMovie(4, "Deep", 1995, 7.5, 9000)]
    tmdb.by_keyword_pages[(50, 2)] = [TmdbMovie(5, "DeepKw", 1980, 7.0, 900)]
    w = Weights(keywords={50: 1.0})
    movies, _, _ = gather(tmdb, [{"tmdb_id": 1}], w, RecommendConfig(favourite_directors=()),
                          date(2026, 12, 20), set(), [], page=2)
    assert {4, 5} <= set(movies)
    assert all(c["page"] == 2 for c in tmdb.keyword_calls)


def test_gather_skips_failing_seed_and_keeps_others(caplog):
    tmdb = StubTmdb()
    tmdb.movies[1] = TmdbDetails(1, "Seed", 1990, None, None, None)
    tmdb.recs[1] = [TmdbMovie(2, "Rec", 1991)]
    with caplog.at_level("WARNING", logger="tvhub.pools"):
        movies, _, _ = gather(
            tmdb, [{"tmdb_id": 999}, {"tmdb_id": 1}], Weights(), RecommendConfig(favourite_directors=()), date(2026, 12, 20), set(), {}
        )
    assert set(movies) == {2}
    assert "999" in caplog.text


def test_discover_mood_sends_all_constraints():
    tmdb = StubTmdb()
    tmdb.discover_mood(
        genre_ids=(27,), keyword_ids=(10,), year_from=1950, year_to=1959,
        countries=("US",), runtime_max=120, sort_by="vote_count.desc", page=2,
    )
    assert tmdb.discover_calls == [{
        "genre_ids": [27], "keyword_ids": [10], "year_from": 1950, "year_to": 1959,
        "countries": ["US"], "runtime_max": 120, "sort_by": "vote_count.desc", "page": 2,
    }]


def test_gather_mood_uses_anchors_and_constraints():
    tmdb = StubTmdb()
    tmdb.recs[10] = [TmdbMovie(101, "Neighbour", 2006)]
    tmdb.discover_results = [TmdbMovie(102, "Classic Horror", 1955)]
    q = MoodQuery(anchors=("Anchor Film",), anchor_ids=(10,), genres=("horror",),
                  keywords=((99, "zombie"),), era=(1950, 1959))
    out = gather_mood(tmdb, q, excluded_tmdb=set())
    assert set(out or {}) == {101, 102}
    # The discover calls run in parallel, so pick the keyword variant by content, not position.
    keyword_calls = [c for c in tmdb.discover_calls if c["keyword_ids"]]
    assert keyword_calls
    for call in keyword_calls:
        assert call["genre_ids"] == [27]
        assert call["year_from"] == 1950 and call["year_to"] == 1959
        assert call["keyword_ids"] == [99]


def test_gather_mood_every_variant_carries_country_and_runtime():
    tmdb = StubTmdb()
    q = MoodQuery(genres=("thriller",), keywords=((99, "slow burn"),), era=(1970, 1979),
                  countries=("FR",), runtime_max=120)
    gather_mood(tmdb, q, excluded_tmdb=set())
    assert {bool(c["keyword_ids"]) for c in tmdb.discover_calls} == {True, False}
    for call in tmdb.discover_calls:
        assert call["countries"] == ["FR"]
        assert call["runtime_max"] == 120


def test_gather_mood_filters_exclusions_and_returns_none_on_failure():
    tmdb = StubTmdb()
    tmdb.fail = True
    q = MoodQuery(genres=("horror",))
    assert gather_mood(tmdb, q, excluded_tmdb=set()) is None

def test_gather_mood_merges_concurrently_with_sequential_page_semantics(caplog):
    m1 = TmdbMovie(1, "Horror One", 1951)
    m2 = TmdbMovie(2, "Horror Two", 1952)
    m2_dup = TmdbMovie(2, "Horror Two duplicate", 1952)
    m3 = TmdbMovie(3, "Excluded", 1953)
    m4 = TmdbMovie(4, "After failure", 1954)
    m5 = TmdbMovie(5, "Variant One", 1955)
    m6 = TmdbMovie(6, "Variant Two", 1956)
    m1_dup = TmdbMovie(1, "Horror One duplicate", 1951)

    recs = {
        (10, 1): [m1, m2],
        (11, 1): TmdbError("anchor down"),
    }
    discover = {
        ((), 1): [m2_dup, m3],
        ((), 2): TmdbError("middle page down"),
        ((), 3): [m4],
        ((99,), 1): [m3, m5],
        ((99,), 2): [m6, m2_dup],
        ((99,), 3): [m1_dup],
    }

    class MoodFake:
        def recommendations(self, tmdb_id: int, page: int = 1) -> list[TmdbMovie]:
            response = recs[(tmdb_id, page)]
            if isinstance(response, Exception):
                raise response
            return response

        def discover_mood(self, **kwargs: object) -> list[TmdbMovie]:
            response = discover[(kwargs.get("keyword_ids", ()), kwargs["page"])]
            if isinstance(response, Exception):
                raise response
            return response

    q = MoodQuery(
        anchors=("One", "Two"), anchor_ids=(10, 11),
        genres=("horror",), keywords=((99, "zombie"),), era=(1950, 1959),
    )
    out = gather_mood(MoodFake(), q, excluded_tmdb={3})
    assert out is not None
    assert list(out) == [1, 2, 5, 6]
    assert out[1] is m1
    assert out[2] is m2
    assert out[5] is m5
    assert out[6] is m6
    assert "anchor" in caplog.text


def test_gather_mood_fake_all_calls_failing_returns_none():
    class FailingFake:
        def recommendations(self, tmdb_id: int, page: int = 1) -> list[TmdbMovie]:
            raise TmdbError("down")

        def discover_mood(self, **kwargs: object) -> list[TmdbMovie]:
            raise TmdbError("down")

    q = MoodQuery(anchor_ids=(10,), genres=("horror",))
    assert gather_mood(FailingFake(), q, excluded_tmdb=set()) is None
