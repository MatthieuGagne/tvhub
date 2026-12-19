from contextlib import contextmanager
from pathlib import Path

from stub_tmdb import StubTmdb
from tvhub import db, library
from tvhub.backfill import backfill_posters, backfill_tmdb, match_film
from tvhub.tmdb import TmdbDetails, TmdbMovie


def connect_factory(path: Path):
    @contextmanager
    def connect():
        conn = db.connect(path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()
    return connect


def test_backfill_posters_replaces_justwatch_posters_and_reruns(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    jw_poster = "https://images.justwatch.com/poster/1/s332/x.jpg"
    with connect() as conn:
        alien = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348, poster_url=jw_poster)
        bare = library.find_or_create_film(conn, title="No Poster", year=2001, tmdb_id=7, poster_url=jw_poster)
        gone = library.find_or_create_film(conn, title="Gone", year=2002, tmdb_id=8)
        library.find_or_create_film(conn, title="No TMDB", year=2003, letterboxd_slug="no-tmdb")
    tmdb_poster = "https://image.tmdb.org/t/p/w342/alien.jpg"
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None, poster_url=tmdb_poster)
    tmdb.movies[7] = TmdbDetails(7, "No Poster", 2001, None, None, None)

    first = backfill_posters(connect, tmdb)
    assert (first.updated, first.skipped, [f[0] for f in first.failed]) == (2, 0, [gone])
    with connect() as conn:
        assert library.get_film(conn, alien)["poster_url"] == tmdb_poster
        assert library.get_film(conn, bare)["poster_url"] is None  # no TMDB poster means no poster

    again = backfill_posters(connect, tmdb)
    assert (again.updated, again.skipped, len(again.failed)) == (0, 2, 1)


def test_match_needs_year_within_one_or_matching_title() -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Stalker"] = [TmdbMovie(1398, "Stalker", 1979)]
    tmdb.search_results["Nope"] = [TmdbMovie(5, "Something Else", 1950)]
    assert match_film(tmdb, "Stalker", 1980).tmdb_id == 1398
    assert match_film(tmdb, "Nope", 2022) is None
    assert match_film(tmdb, "Nope", None) is None


def test_match_accepts_original_title_by_year() -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Stalker"] = [TmdbMovie(1398, "Сталкер", 1980)]
    assert match_film(tmdb, "Stalker", 1979).tmdb_id == 1398


def test_backfill_dry_run_then_apply_and_conflicts(tmp_path: Path) -> None:
    connect = connect_factory(tmp_path / "t.db")
    with connect() as conn:
        a = library.find_or_create_film(conn, title="Stalker", year=1979, letterboxd_slug="stalker")
        b = library.find_or_create_film(conn, title="Stalker", year=1979, letterboxd_slug="stalker-dup")
        c = library.find_or_create_film(conn, title="Ghost Film", year=2001, letterboxd_slug="ghost")
    tmdb = StubTmdb()
    tmdb.search_results["Stalker"] = [TmdbMovie(1398, "Stalker", 1979)]

    dry = backfill_tmdb(connect, tmdb, apply=False)
    assert [m.film_id for m in dry.matched] == [a]
    assert [(m.film_id, other) for m, other in dry.conflicts] == [(b, a)]
    assert [u[0] for u in dry.unmatched] == [c]
    with connect() as conn:
        assert library.film_id_for_tmdb(conn, 1398) is None  # dry run wrote nothing

    backfill_tmdb(connect, tmdb, apply=True)
    with connect() as conn:
        assert library.film_id_for_tmdb(conn, 1398) == a
