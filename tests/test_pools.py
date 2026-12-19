from stub_tmdb import StubTmdb
from tvhub.pools import build_pool
from tvhub.text import plain
from tvhub.tmdb import TmdbDetails, TmdbMovie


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
