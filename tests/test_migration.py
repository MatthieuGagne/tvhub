from pathlib import Path

import pytest

from tvhub import db

STUB = "1970-01-01T00:00:00+00:00"


def test_fresh_database_gets_current_schema(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('x', ?)", (STUB,))


def test_seed_creates_watchlist_when_missing(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    rows = conn.execute("SELECT name, source, remove_when_watched FROM playlist").fetchall()
    assert [tuple(r) for r in rows] == [("Watchlist", "local", 1)]


def test_schema_init_is_idempotent(tmp_path: Path) -> None:
    db.connect(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1
    assert [r[0] for r in conn.execute("SELECT name FROM playlist")] == ["Watchlist"]


def test_v23_adds_offer_miss_and_offer_refresh(tmp_path):
    path = tmp_path / "v22.db"
    conn = db.connect(path)
    with conn:
        conn.execute("DROP TABLE offer_miss")
        conn.execute("DROP TABLE offer_refresh")
        conn.execute(
            "INSERT INTO film (title, year, letterboxd_slug, fetched_at) VALUES ('A', 2000, 'a', '2026-01-01')"
        )
        conn.execute("UPDATE schema_version SET version = 22")
    conn.close()

    conn = db.connect(path)  # migrates
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"offer_miss", "offer_refresh"} <= tables
        assert conn.execute("SELECT title FROM film").fetchone()[0] == "A"
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


def test_database_more_than_one_version_behind_is_refused(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "old.db")
    conn.execute("UPDATE schema_version SET version = 21")
    conn.commit()
    conn.close()
    with pytest.raises(db.MigrationError, match="schema version 21"):
        db.connect(tmp_path / "old.db")
