from datetime import datetime, timezone
from pathlib import Path

import pytest

from stub_tmdb import StubTmdb
from tvhub import db, library, seen_session
from tvhub.tmdb import TmdbDetails

NOW = datetime(2026, 12, 19, 20, 30, tzinfo=timezone.utc)
NOW_ISO = "2026-12-19T20:30:00+00:00"


def make_tmdb() -> StubTmdb:
    tmdb = StubTmdb()
    tmdb.movies[101] = TmdbDetails(
        101, "Casino", 1995, 178, "Martin Scorsese", None, poster_url="https://img/casino.jpg"
    )
    tmdb.movies[102] = TmdbDetails(102, "Goodfellas", 1990, 146, "Martin Scorsese", None)
    return tmdb


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def answer_row(conn, film_id: int):
    return conn.execute("SELECT * FROM seen_session_answer WHERE film_id = ?", (film_id,)).fetchone()


def diary_rows(conn):
    return conn.execute("SELECT * FROM diary_entry ORDER BY id").fetchall()


def test_film_row_gets_details_from_tmdb(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "not_seen", now=NOW)
    film = library.get_film(conn, out["film_id"])
    assert (film["title"], film["year"], film["poster_url"]) == (
        "Casino", 1995, "https://img/casino.jpg"
    )
    assert film["tmdb_id"] == 101
    assert out == {"film_id": film["id"], "title": "Casino", "status": "not_seen", "diary_entry_id": None}


def test_seen_with_rating_review_and_liked_adds_diary_entry(conn) -> None:
    out = seen_session.answer(
        conn, make_tmdb(), 101, "seen", rating=4.5, review="Great", liked=True, now=NOW
    )
    entries = diary_rows(conn)
    assert len(entries) == 1
    entry = entries[0]
    assert out["diary_entry_id"] == entry["id"]
    assert entry["film_id"] == out["film_id"]
    assert entry["watched_date"] == "2026-12-19"
    assert entry["rating"] == 4.5
    assert entry["review_text"] == "Great"
    assert entry["liked"] == 1
    assert entry["tags"] is None
    assert entry["origin"] == "app"
    assert entry["lb_sync_state"] == "pending"
    answer = answer_row(conn, out["film_id"])
    assert (answer["status"], answer["answered_at"]) == ("seen", NOW_ISO)


def test_abandoned_without_rating_adds_dated_diary_entry_with_tag(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "abandoned", now=NOW)
    entries = diary_rows(conn)
    assert len(entries) == 1
    entry = entries[0]
    assert out["diary_entry_id"] == entry["id"]
    assert entry["watched_date"] == "2026-12-19"
    assert entry["rating"] is None
    assert entry["tags"] == "abandoned"
    assert entry["origin"] == "app"
    assert entry["lb_sync_state"] == "pending"
    assert answer_row(conn, out["film_id"])["status"] == "abandoned"


def test_seen_without_rating_is_rejected_and_writes_nothing(conn) -> None:
    with pytest.raises(ValueError):
        seen_session.answer(conn, make_tmdb(), 101, "seen", now=NOW)
    assert diary_rows(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_vague_marks_seen_film_source_session_without_diary_entry(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "vague", now=NOW)
    assert out["diary_entry_id"] is None
    assert diary_rows(conn) == []
    seen = library.list_seen_films(conn)
    assert [(r["film_id"], r["source"], r["added_at"]) for r in seen] == [
        (out["film_id"], "session", NOW_ISO)
    ]
    assert answer_row(conn, out["film_id"])["status"] == "vague"


def test_not_seen_writes_only_the_answer_row(conn) -> None:
    out = seen_session.answer(conn, make_tmdb(), 101, "not_seen", now=NOW)
    assert out["diary_entry_id"] is None
    assert diary_rows(conn) == []
    assert library.list_seen_films(conn) == []
    assert library.list_playlists(conn) == []
    assert [tuple(r) for r in conn.execute("SELECT film_id, status, answered_at FROM seen_session_answer")] == [
        (out["film_id"], "not_seen", NOW_ISO)
    ]


def test_want_adds_to_local_playlist_and_reuses_it(conn) -> None:
    tmdb = make_tmdb()
    first = seen_session.answer(conn, tmdb, 101, "want", now=NOW)
    second = seen_session.answer(conn, tmdb, 102, "want", now=NOW)
    assert first["film_id"] != second["film_id"]
    playlists = library.list_playlists(conn)
    assert [(p["name"], p["source"]) for p in playlists] == [("From seen sessions", "local")]
    entries = library.playlist_entries(conn, playlists[0]["id"])
    assert [e["tmdb_id"] for e in entries] == [101, 102]
    assert answer_row(conn, first["film_id"])["status"] == "want"
    assert answer_row(conn, second["film_id"])["status"] == "want"


def test_unknown_status_is_rejected(conn) -> None:
    with pytest.raises(ValueError):
        seen_session.answer(conn, make_tmdb(), 101, "bogus", now=NOW)
    assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM seen_session_answer").fetchone()[0] == 0


def test_record_session_answer_upserts(conn) -> None:
    with conn:
        film_id = library.find_or_create_film(conn, title="Casino", year=1995, tmdb_id=101)
        library.record_session_answer(conn, film_id, "not_seen", NOW_ISO)
        library.record_session_answer(conn, film_id, "want", "2026-12-20T00:00:00+00:00")
    row = answer_row(conn, film_id)
    assert (row["status"], row["answered_at"]) == ("want", "2026-12-20T00:00:00+00:00")


def test_local_playlist_id_finds_or_creates(conn) -> None:
    with conn:
        pid = library.local_playlist_id(conn, "Mine")
        assert library.local_playlist_id(conn, "Mine") == pid
        other = library.local_playlist_id(conn, "Other")
    assert other != pid
    assert library.get_playlist(conn, pid)["source"] == "local"
