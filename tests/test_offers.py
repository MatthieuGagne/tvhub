from datetime import timedelta
from pathlib import Path

import pytest

from tvhub import db, identity, library, offers
from tvhub.justwatch import JustWatchDetails
from tvhub.models import RentalOffer, StreamOffer, load_offers

NOW = "2026-12-16T20:00:00+00:00"
EIGHT_DAYS_LATER = "2026-12-24T20:00:00+00:00"
TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
RENTAL = RentalOffer("itunes", "Apple TV Store", "rent", "CA$ 4.99", ("HD",), False, None)


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        yield c
    c.close()


def test_round_trip_keeps_offers_details_and_rentals(conn) -> None:
    details = JustWatchDetails(("Horror",), ("US",), 7.8, 1000, 7.5, 0.9)
    ending = StreamOffer("crave", "Crave", "https://crave.ca/movie/1", available_to="2027-01-31")
    offers.store(conn, "jw1", [TUBI, ending], NOW, details=details, rentals=[RENTAL])
    got = offers.fresh(conn, "jw1", NOW)
    assert got == offers.StoredOffers([TUBI, ending], details, [RENTAL])


def test_offers_only_write_keeps_details_and_rentals(conn) -> None:
    details = JustWatchDetails(("Horror",))
    offers.store(conn, "jw1", [], NOW, details=details, rentals=[RENTAL])
    offers.store(conn, "jw1", [TUBI], NOW)
    got = offers.fresh(conn, "jw1", NOW)
    assert got.offers == [TUBI] and got.details == details and got.rentals == [RENTAL]


def test_offers_older_than_ttl_are_not_fresh(conn) -> None:
    offers.store(conn, "jw1", [TUBI], NOW)
    assert offers.fresh(conn, "jw1", EIGHT_DAYS_LATER) is None
    assert offers.fresh_many(conn, ["jw1"], EIGHT_DAYS_LATER) == {}
    assert offers.OFFER_TTL == timedelta(days=7)


def test_fresh_many_returns_only_stored_ids(conn) -> None:
    offers.store(conn, "jw1", [TUBI], NOW)
    assert offers.fresh_many(conn, ["jw1", "jw2"], NOW) == {"jw1": [TUBI]}

def playlist_film(conn, title: str, *, jw: str | None, playlist: str = "Watchlist") -> int:
    film_id = identity.find_or_create(conn, title=title, year=2000, justwatch_id=jw)
    library.add_playlist_entry(conn, library.local_playlist_id(conn, playlist), film_id, NOW)
    return film_id


def pool_film(conn, title: str, *, jw: str | None) -> int:
    film_id = identity.find_or_create(conn, title=title, year=2000, justwatch_id=jw)
    library.bank_pool_films(
        conn,
        [library.PoolRow(film_id, None, title, 2000, "new", "both", None, 50.0, None, None, NOW)],
    )
    return film_id


def test_due_puts_playlist_films_before_pool_films_and_missing_before_oldest(conn) -> None:
    a = playlist_film(conn, "A", jw="jwA")  # stored, stale
    b = playlist_film(conn, "B", jw="jwB")  # never stored
    c = pool_film(conn, "C", jw="jwC")      # never stored
    d = playlist_film(conn, "D", jw="jwD")  # fresh
    offers.store(conn, "jwA", [], "2026-12-01T00:00:00+00:00")
    offers.store(conn, "jwD", [], NOW)
    assert [f.film_id for f in offers.due(conn, NOW, 10)] == [b, a, c]
    assert [f.film_id for f in offers.due(conn, NOW, 1)] == [b]


def test_due_skips_films_recently_unmatched(conn) -> None:
    e = playlist_film(conn, "E", jw=None)
    offers.store_miss(conn, e, NOW)
    assert offers.due(conn, NOW, 10) == []
    assert [f.film_id for f in offers.due(conn, EIGHT_DAYS_LATER, 10)] == [e]


def test_due_lists_a_film_once_when_in_two_playlists_and_the_pool(conn) -> None:
    film_id = playlist_film(conn, "F", jw="jwF", playlist="Watchlist")
    library.add_playlist_entry(conn, library.local_playlist_id(conn, "Other"), film_id, NOW)
    library.bank_pool_films(
        conn,
        [library.PoolRow(film_id, None, "F", 2000, "new", "both", None, 50.0, None, None, NOW)],
    )
    assert offers.due(conn, NOW, 10) == [offers.DueFilm(film_id, "F", 2000, None, "jwF")]

def test_due_runs_on_libsql_with_positional_params(tmp_path: Path) -> None:
    film_conn = db._open_libsql(tmp_path / "t.db", sync_url=None, auth_token=None)
    try:
        db.init_schema(film_conn)
        with film_conn:
            film_id = playlist_film(film_conn, "L", jw="jwL")
            assert [f.film_id for f in offers.due(film_conn, NOW, 10)] == [film_id]
    finally:
        film_conn.close()


def test_start_run_refuses_a_live_run_and_fails_a_stale_one(conn) -> None:
    run_id = offers.start_run(conn, NOW)
    assert run_id is not None
    assert offers.start_run(conn, NOW) is None
    eleven_minutes_later = "2026-12-16T20:11:00+00:00"
    new_id = offers.start_run(conn, eleven_minutes_later)
    assert new_id is not None and new_id != run_id
    row = conn.execute("SELECT status, error FROM offer_refresh WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "failed"
    assert row["error"] == "refresh interrupted (server stopped)"


def test_stored_offers_from_before_available_to_load_with_none() -> None:
    assert load_offers('[{"service_id":"a","service_name":"A","target_url":"u","french_audio":false}]')[0].available_to is None
