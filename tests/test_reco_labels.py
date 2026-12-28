from datetime import date

import pytest

from tvhub import db, library
from tvhub.models import LogRequest
from tvhub.reco.labels import is_hit, label


@pytest.mark.parametrize(
    ("rating", "liked", "abandoned", "expected"),
    [
        (5.0, False, False, (1, 1.5)),
        (4.5, False, False, (1, 1.5)),
        (3.5, True, False, (1, 1.5)),
        (4.0, False, False, (1, 1.0)),
        (3.0, False, False, (1, 1.0)),
        (2.5, False, False, (0, 0.5)),
        (2.0, False, False, (0, 1.0)),
        (None, True, False, (1, 1.5)),
        (4.0, False, True, (0, 1.0)),
        (None, False, False, None),
    ],
)
def test_label(rating, liked, abandoned, expected):
    assert label(rating, liked, abandoned) == expected


def test_is_hit_threshold_is_three_stars():
    assert is_hit(3.0) and not is_hit(2.5) and not is_hit(None)


def test_rated_history_keeps_latest_rating_and_date(tmp_path):
    conn = db.connect(tmp_path / "h.db")
    try:
        with conn:
            fid = library.find_or_create_film(conn, title="A", year=1990, tmdb_id=10)
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2025, 1, 1), rating=2.0), origin="app")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 6, 1), rating=4.0), origin="app")
            library.find_or_create_film(conn, title="No tmdb", year=1990)
        rows = library.rated_history(conn)
    finally:
        conn.close()
    assert [(r["tmdb_id"], r["rating"], r["last_watched"]) for r in rows] == [(10, 4.0, "2026-06-01")]

