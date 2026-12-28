from datetime import date

from tvhub import db, identity, library
from tvhub.models import LogRequest
from tvhub.reco.labels import is_hit, is_positive


def test_is_hit_threshold_is_three_stars():
    assert is_hit(3.0) and not is_hit(2.5) and not is_hit(None)


def test_is_positive_is_liked_or_rated_three_stars_and_up_unless_abandoned():
    assert is_positive(5.0, False, False)
    assert is_positive(3.0, False, False)
    assert is_positive(None, True, False)
    assert not is_positive(2.0, False, False)
    assert not is_positive(None, False, False)
    assert not is_positive(4.0, True, True)


def test_rated_history_keeps_latest_rating(tmp_path):
    conn = db.connect(tmp_path / "h.db")
    try:
        with conn:
            fid = identity.find_or_create(conn, title="A", year=1990, tmdb_id=10)
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2025, 1, 1), rating=2.0), origin="app")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 6, 1), rating=4.0), origin="app")
            identity.find_or_create(conn, title="No tmdb", year=1990)
        rows = library.rated_history(conn)
    finally:
        conn.close()
    assert [(r["tmdb_id"], r["rating"]) for r in rows] == [(10, 4.0)]

