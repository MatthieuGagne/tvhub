from datetime import timedelta
from pathlib import Path

import pytest

from tvhub import db, offers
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
    offers.store(conn, "jw1", [TUBI], NOW, details=details, rentals=[RENTAL])
    got = offers.fresh(conn, "jw1", NOW)
    assert got == offers.StoredOffers([TUBI], details, [RENTAL])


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

def test_stored_offers_from_before_available_to_load_with_none() -> None:
    assert load_offers('[{"service_id":"a","service_name":"A","target_url":"u","french_audio":false}]')[0].available_to is None
