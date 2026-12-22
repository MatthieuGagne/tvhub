import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tvhub import db

STUB = "1970-01-01T00:00:00+00:00"


def _make_v6_database(path: Path) -> None:
    """Create a v6 database by running SCHEMA without the v7 tables, pinned at version 6."""
    pool = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS recommendation_pool")
    version = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS schema_version")
    v6_schema = db.SCHEMA[:pool] + db.SCHEMA[version:]
    raw = sqlite3.connect(path)
    raw.executescript(v6_schema)
    raw.execute("DELETE FROM schema_version")
    raw.execute("INSERT INTO schema_version VALUES (6)")
    raw.commit()
    raw.close()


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


def test_future_migration_runs_when_version_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[bool] = []

    def fake_migrate(conn: Any) -> None:
        calls.append(True)
        conn.execute("UPDATE schema_version SET version = 7")

    monkeypatch.setattr(db, "SCHEMA_VERSION", 7)
    monkeypatch.setattr(db, "MIGRATIONS", {7: fake_migrate})
    conn = db.connect(tmp_path / "t.db")
    conn.execute("UPDATE schema_version SET version = 6")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert calls == [True]
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 7


def test_migrate_v6_to_v7_adds_pool_tables(tmp_path: Path) -> None:
    path = tmp_path / "v6.db"
    _make_v6_database(path)
    raw = sqlite3.connect(path)
    before = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    raw.close()
    assert {"recommendation_pool", "film_offer", "tmdb_miss"} - before

    conn = db.connect(path)
    with conn:
        version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert version == 7
    assert {"recommendation_pool", "film_offer", "tmdb_miss"} <= tables


def test_fresh_database_has_v7_pool_tables(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert version == 7
    assert {"recommendation_pool", "film_offer", "tmdb_miss"} <= tables


def test_migrate_v6_cleans_up_one_shot_recommendations(tmp_path: Path) -> None:
    path = tmp_path / "v6.db"
    _make_v6_database(path)
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("INSERT INTO film (title, fetched_at) VALUES ('old', ?)", (STUB,))
    raw.execute("INSERT INTO film (title, fetched_at) VALUES ('kept', ?)", (STUB,))
    raw.execute("INSERT INTO recommendation_batch (created_at, status) VALUES ('2026-01-01', 'ok')")
    raw.execute(
        "INSERT INTO recommendation_item (batch_id, position, film_id, title, score, reason, source) "
        "VALUES (1, 0, 1, 'old', 50.0, 'r', 'tmdb')"
    )
    raw.execute("INSERT INTO recommendation_exclusion (film_id, kind, created_at) VALUES (1, 'shown', '2026-01-01')")
    raw.execute("INSERT INTO recommendation_exclusion (film_id, kind, created_at) VALUES (2, 'seen', '2026-01-01')")
    raw.commit()
    raw.close()
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM recommendation_batch").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM recommendation_item").fetchone()[0] == 0
    kinds = {r[0] for r in conn.execute("SELECT kind FROM recommendation_exclusion")}
    assert kinds == {"seen"}  # 'shown' dropped, permanent 'seen' preserved
