from pathlib import Path
from typing import Any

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



def test_v22_drops_director_boost_and_llm_rank_score(tmp_path):
    path = tmp_path / "v21.db"
    conn = db.connect(path)
    with conn:
        for table in ("recommendation_item", "recommendation_pool"):
            conn.execute(f"ALTER TABLE {table} ADD COLUMN director_boost REAL")
            conn.execute(f"ALTER TABLE {table} ADD COLUMN llm_rank_score REAL")
        conn.execute(
            "INSERT INTO film (title, year, letterboxd_slug, fetched_at) VALUES ('A', 2000, 'a', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO recommendation_pool (film_id, tmdb_id, title, year, slot, source, director_boost, "
            "code_score, llm_rank_score, gathered_at) VALUES (1, 10, 'A', 2000, 'gem', 'tmdb', 1, 50, 70, '2026-01-01')"
        )
        conn.execute("UPDATE schema_version SET version = 21")
    conn.close()

    conn = db.connect(path)  # migrates
    try:
        for table in ("recommendation_item", "recommendation_pool"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
            assert not {"director_boost", "llm_rank_score"} & cols
        assert conn.execute("SELECT code_score FROM recommendation_pool").fetchone()[0] == 50
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()


def test_database_more_than_one_version_behind_is_refused(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "old.db")
    conn.execute("UPDATE schema_version SET version = 20")
    conn.commit()
    conn.close()
    with pytest.raises(db.MigrationError, match="schema version 20"):
        db.connect(tmp_path / "old.db")
