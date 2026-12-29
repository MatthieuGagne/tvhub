import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tvhub import db

STUB = "1970-01-01T00:00:00+00:00"


def _make_v6_database(path: Path) -> None:
    """Create a v6 database by running SCHEMA without the v7 tables, pinned at version 6.

    The recommendation_item definition is put back to the v7-era shape (genre reason and
    genre_penalty column) so the forward migrations still see the columns they rewrite.
    """
    pool = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS recommendation_pool")
    version = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS schema_version")
    v6_schema = db.SCHEMA[:pool] + db.SCHEMA[version:]
    new_tail = "    feedback_reason TEXT CHECK (feedback_reason IN ('known', 'weak'))\n);"
    old_tail = (
        "    feedback_reason TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak')),\n"
        "    genre_penalty REAL\n);"
    )
    assert new_tail in v6_schema
    v6_schema = v6_schema.replace(new_tail, old_tail, 1)
    # director_boost and llm_rank_score lived on until v22.
    v6_schema = v6_schema.replace(
        "    taste_score REAL,\n", "    taste_score REAL,\n    director_boost REAL,\n    llm_rank_score REAL,\n", 1
    )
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
    assert version == db.SCHEMA_VERSION
    assert {"recommendation_pool", "film_offer", "tmdb_miss"} <= tables


def test_fresh_database_has_v7_pool_tables(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
    tables = {r["name"] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    assert version == db.SCHEMA_VERSION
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


def test_migrate_v10_finishes_sessions_of_logged_films(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Titane', ?)", (STUB,))
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Unlogged', ?)", (STUB,))
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Old log', ?)", (STUB,))
    conn.execute("INSERT INTO service (id, name) VALUES ('tubi', 'Tubi')")
    for fid in (1, 2, 3):
        conn.execute(
            "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check) "
            "VALUES (?, 'tubi', 'open', 'unfinished', '2026-12-10T20:00:00+00:00', 'ok')",
            (fid,),
        )
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (1, '2026-12-10', 'app')")
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (3, '2020-01-01', 'letterboxd')")
    conn.execute("UPDATE schema_version SET version = 9")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    statuses = [r[0] for r in conn.execute("SELECT status FROM play_session ORDER BY film_id")]
    assert statuses == ["finished", "unfinished", "unfinished"]


def test_migrate_v11_finishes_open_sessions_logged_on_local_date(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Titane', ?)", (STUB,))
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Old log', ?)", (STUB,))
    conn.execute("INSERT INTO service (id, name) VALUES ('tubi', 'Tubi')")
    for fid in (1, 2):  # 22:46 local on 12-21 is 03:46 UTC on 12-22
        conn.execute(
            "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check) "
            "VALUES (?, 'tubi', 'open', 'playing', '2026-12-22T03:46:17+00:00', 'ok')",
            (fid,),
        )
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (1, '2026-12-21', 'app')")
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (2, '2026-12-01', 'app')")
    conn.execute("UPDATE schema_version SET version = 10")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    statuses = [r[0] for r in conn.execute("SELECT status FROM play_session ORDER BY film_id")]
    assert statuses == ["finished", "playing"]


def test_migrate_v13_stores_channel_and_allows_null_service(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Titane', ?)", (STUB,))
    conn.execute("INSERT INTO service (id, name, roku_channel_id) VALUES ('tubi', 'Tubi', '41468')")
    conn.execute(
        "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check) "
        "VALUES (1, 'tubi', 'open', 'playing', '2026-12-22T03:46:17+00:00', 'ok')"
    )
    conn.execute("UPDATE schema_version SET version = 12")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    row = conn.execute("SELECT service_id, channel_id FROM play_session WHERE id = 1").fetchone()
    assert (row[0], row[1]) == ("tubi", "41468")  # channel copied from the service
    # service_id is now nullable: a match on an untracked app stores only its channel.
    conn.execute(
        "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check, channel_id) "
        "VALUES (1, NULL, 'open', 'playing', '2026-12-22T04:00:00+00:00', 'ok', '999999')"
    )
    conn.commit()


def test_migrate_v7_to_v8_drops_genre_penalty(tmp_path: Path) -> None:
    path = tmp_path / "v7.db"
    _make_v6_database(path)
    raw = sqlite3.connect(path)
    db.MIGRATIONS[7](raw)
    raw.execute("PRAGMA foreign_keys = ON")
    raw.execute("INSERT INTO film (title, tmdb_id, fetched_at) VALUES ('A', 11, ?)", (STUB,))
    raw.execute("INSERT INTO film (title, tmdb_id, fetched_at) VALUES ('B', 12, ?)", (STUB,))
    raw.execute("INSERT INTO recommendation_batch (created_at, status) VALUES ('2026-12-01', 'ok')")
    raw.execute(
        "INSERT INTO recommendation_item (batch_id, position, film_id, title, score, reason, source, "
        "feedback, feedback_reason, genre_penalty) "
        "VALUES (1, 0, 1, 'A', 50.0, 'r', 'tmdb', 'dismissed', 'genre', 20.0)"
    )
    raw.execute(
        "INSERT INTO recommendation_item (batch_id, position, film_id, title, score, reason, source, "
        "feedback, feedback_reason) VALUES (1, 1, 2, 'B', 60.0, 'r', 'tmdb', 'dismissed', 'known')"
    )
    raw.execute(
        "INSERT INTO recommendation_pool (film_id, tmdb_id, title, slot, source, taste_score, "
        "director_boost, genre_penalty, code_score, gathered_at) "
        "VALUES (2, 12, 'B', 'gem', 'tmdb', 70.0, 5.0, 15.0, 60.0, '2026-12-01T00:00:00+00:00')"
    )
    raw.commit()
    raw.close()
    conn = db.connect(path)
    with conn:
        version = conn.execute("SELECT version FROM schema_version").fetchone()[0]
        item_cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_item)")}
        pool_cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_pool)")}
        reasons = [tuple(r) for r in conn.execute(
            "SELECT feedback, feedback_reason FROM recommendation_item ORDER BY position")]
        pool = [dict(r) for r in conn.execute("SELECT film_id, code_score FROM recommendation_pool")]
    assert version == db.SCHEMA_VERSION
    assert "genre_penalty" not in item_cols
    assert "genre_penalty" not in pool_cols
    assert reasons == [("dismissed", None), ("dismissed", "known")]
    assert pool == [{"film_id": 2, "code_score": 75.0}]


def _make_v9_database(path: Path) -> None:
    """Run SCHEMA with the toutv_title table reverted to its pre-v12 (no tmdb_id) shape, pinned at v9."""
    start = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS toutv_title")
    end = db.SCHEMA.index("CREATE TABLE IF NOT EXISTS recommendation_batch")
    v9_schema = db.SCHEMA[:start] + (
        "CREATE TABLE IF NOT EXISTS toutv_title (\n"
        "    kind TEXT NOT NULL CHECK (kind IN ('film', 'serie')),\n"
        "    slug TEXT NOT NULL,\n"
        "    key TEXT NOT NULL,\n"
        "    title TEXT NOT NULL,\n"
        "    info TEXT NOT NULL,\n"
        "    tier TEXT NOT NULL,\n"
        "    fetched_at TEXT NOT NULL,\n"
        "    image_url TEXT NOT NULL DEFAULT '',\n"
        "    PRIMARY KEY (kind, slug)\n"
        ");\n"
    ) + db.SCHEMA[end:]
    raw = sqlite3.connect(path)
    raw.executescript(v9_schema)
    raw.execute("DELETE FROM schema_version")
    raw.execute("INSERT INTO schema_version VALUES (9)")
    raw.commit()
    raw.close()


def test_migrate_v9_to_v12_adds_toutv_tmdb_id(tmp_path: Path) -> None:
    path = tmp_path / "v9.db"
    _make_v9_database(path)
    raw = sqlite3.connect(path)
    raw.execute("INSERT INTO toutv_title (kind, slug, key, title, info, tier, fetched_at, image_url) "
                "VALUES ('film', 'tootsie', '1', 'Tootsie', 'Drame | 117 min', 'Member', ?, '')", (STUB,))
    raw.commit()
    raw.close()
    conn = db.connect(path)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(toutv_title)")}
    assert {"tmdb_id", "year", "poster_url"} <= cols
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    # existing row survives with the new columns NULL
    row = conn.execute("SELECT tmdb_id, year, poster_url FROM toutv_title WHERE slug = 'tootsie'").fetchone()
    assert row["tmdb_id"] is None and row["year"] is None and row["poster_url"] is None


def test_migrate_v14_adds_film_backdrop(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("ALTER TABLE film DROP COLUMN backdrop_url")
    conn.execute("UPDATE schema_version SET version = 13")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert "backdrop_url" in {r[1] for r in conn.execute("PRAGMA table_info(film)")}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION


def test_migrate_v15_adds_film_offer_rentals(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("ALTER TABLE film_offer DROP COLUMN rentals")
    conn.execute("INSERT INTO film_offer (justwatch_id, offers, fetched_at) VALUES ('tm1', '[]', ?)", (STUB,))
    conn.execute("UPDATE schema_version SET version = 14")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT rentals FROM film_offer WHERE justwatch_id = 'tm1'").fetchone()["rentals"] is None
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION


def test_migrate_v16_adds_film_youtube_rental(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("ALTER TABLE film DROP COLUMN youtube_video_id")
    conn.execute("ALTER TABLE film DROP COLUMN youtube_checked_at")
    conn.execute("UPDATE schema_version SET version = 15")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert {"youtube_video_id", "youtube_checked_at"} <= {r[1] for r in conn.execute("PRAGMA table_info(film)")}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION


def test_v20_adds_ranker_model_and_ranker_fit(tmp_path):
    conn = db.connect(tmp_path / "v20.db")
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_item)")}
        assert "ranker_fit" in cols
        conn.execute("SELECT version, model, metrics, created_at FROM ranker_model")
    finally:
        conn.close()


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


def test_v21_adds_mood_state_and_pool_kind(tmp_path):
    from tvhub import db

    path = tmp_path / "v20.db"
    conn = db.connect(path)
    with conn:
        conn.executescript(db.SCHEMA)
        conn.execute("UPDATE schema_version SET version = 20")
        conn.execute(
            "INSERT INTO film (title, year, letterboxd_slug, fetched_at) VALUES ('A', 2000, 'a', '2026-01-01')"
        )
        conn.execute(
            "INSERT INTO recommendation_pool (film_id, tmdb_id, title, year, slot, source, "
            "code_score, available, gathered_at) VALUES (1, 10, 'A', 2000, 'gem', 'tmdb', 50, 'Tubi', '2026-01-01')"
        )
    conn.close()

    conn = db.connect(path)  # migrates
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert "recommendation_mood" in tables
        pool = conn.execute("SELECT pool FROM recommendation_pool WHERE tmdb_id = 10").fetchone()
        assert pool["pool"] == "normal"
        batch_cols = {r[1] for r in conn.execute("PRAGMA table_info(recommendation_batch)")}
        assert "mood" in batch_cols
        meta_cols = {r[1] for r in conn.execute("PRAGMA table_info(tmdb_meta)")}
        assert {"runtime", "countries"} <= meta_cols
        assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    finally:
        conn.close()
