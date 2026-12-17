import sqlite3
from pathlib import Path

import pytest

from tvhub import db


def test_connect_creates_schema_and_parent_dir(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "t.db"
    conn = db.connect(path)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {
        "film", "service", "content_link", "diary_entry", "play_session",
        "playlist", "playlist_entry", "import_run", "toutv_title",
    } <= tables
    conn.close()
    db.connect(path).close()  # re-connecting to an existing database must not fail


def test_foreign_keys_enforced(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(
                "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)"
                " VALUES (999, 'nope', 'open', 'playing', '2026-01-01T00:00:00+00:00', 'pending')"
            )


def test_session_status_is_constrained(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    with conn:
        conn.execute("INSERT INTO service (id, name) VALUES ('tubi', 'Tubi')")
        conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('x', 'X', '2026-01-01T00:00:00+00:00')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(
                "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)"
                " VALUES (1, 'tubi', 'open', 'bogus', '2026-01-01T00:00:00+00:00', 'pending')"
            )


def test_obsolete_toutv_film_table_is_dropped(tmp_path: Path) -> None:
    path = tmp_path / "t.db"
    conn = db.connect(path)
    with conn:
        conn.execute("CREATE TABLE toutv_film (slug TEXT PRIMARY KEY)")
    conn.close()
    conn = db.connect(path)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "toutv_film" not in tables and "toutv_title" in tables
    conn.close()


def test_import_run_is_single_row(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    with conn:
        conn.execute("INSERT INTO import_run (id, imported_at, filename) VALUES (1, '2026-01-01T00:00:00+00:00', 'a.zip')")
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute("INSERT INTO import_run (id, imported_at) VALUES (1, '2026-01-02T00:00:00+00:00')")
