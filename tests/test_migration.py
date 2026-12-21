import sqlite3
from pathlib import Path

import pytest

from tvhub import db

V0 = (Path(__file__).parent / "fixtures" / "schema_v0.sql").read_text(encoding="utf-8")
STUB = "1970-01-01T00:00:00+00:00"


def legacy(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(V0)
    conn.executescript(f"""
        INSERT INTO film (id, letterboxd_slug, title, year, tmdb_id, fetched_at) VALUES
          (1, 'alien', 'Alien', 1979, 348, '{STUB}'), (2, 'heat', 'Heat', 1995, NULL, '{STUB}');
        INSERT INTO service (id, name) VALUES ('tubi', 'Tubi');
        INSERT INTO diary_entry (id, film_id, watched_date, origin, post_state, synced_at, letterboxd_url)
          VALUES (10, 1, '2026-01-01', 'letterboxd', 'posted', '2026-01-02', 'https://x/1'),
                 (11, 2, '2026-02-01', 'app', 'pending', NULL, NULL);
        INSERT INTO play_session (id, film_id, service_id, plan, status, started_at, launch_check, diary_entry_id)
          VALUES (5, 2, 'tubi', 'open', 'finished', '{STUB}', 'ok', 11);
        INSERT INTO recommendation_batch (id, created_at, status) VALUES (1, '{STUB}', 'ok');
        INSERT INTO recommendation_item (batch_id, position, film_id, letterboxd_slug, title, year, source, score, lbd_score)
          VALUES (1, 0, 1, 'alien', 'Alien', 1979, 'letterboxd', 80, 12.5),
                 (1, 1, NULL, 'orphan-item', 'Orphan Item', 2010, 'letterboxd', 70, NULL);
        INSERT INTO recommendation_exclusion (slug, title, year, kind, created_at)
          VALUES ('heat', 'Heat', 1995, 'shown', '{STUB}'), ('orphan', 'Orphan', 2009, 'seen', '{STUB}');
        INSERT INTO seen_film (slug, title, year, source, added_at) VALUES ('alien', 'Alien', 1979, 'letterboxd', '{STUB}');
        INSERT INTO import_run (id, imported_at) VALUES (1, '{STUB}');
    """)
    conn.commit()
    return conn


def test_migrates_legacy_database(tmp_path: Path) -> None:
    legacy(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('No slug', ?)", (STUB,))  # slug now optional
    diary = {r["id"]: r for r in conn.execute("SELECT * FROM diary_entry")}
    assert (diary[10]["lb_sync_state"], diary[10]["lb_synced_at"]) == ("synced", "2026-01-02")
    assert diary[10]["lb_entry_id"] == "https://x/1"
    assert diary[11]["lb_sync_state"] == "pending"
    assert conn.execute("SELECT diary_entry_id FROM play_session WHERE id = 5").fetchone()[0] == 11
    items = {r["title"]: r for r in conn.execute("SELECT * FROM recommendation_item")}
    assert (items["Alien"]["film_id"], items["Alien"]["pool_score"], items["Alien"]["source"]) == (
        1, 12.5, "letterboxd",
    )
    orphan_item_film = conn.execute(
        "SELECT id FROM film WHERE letterboxd_slug = 'orphan-item'"
    ).fetchone()[0]
    assert items["Orphan Item"]["film_id"] == orphan_item_film
    exclusions = {r["film_id"]: r["kind"] for r in conn.execute("SELECT * FROM recommendation_exclusion")}
    orphan = conn.execute("SELECT id FROM film WHERE letterboxd_slug = 'orphan'").fetchone()[0]
    assert exclusions == {2: "shown", orphan: "seen"}
    assert [r["film_id"] for r in conn.execute("SELECT * FROM seen_film")] == [1]
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'import_run'").fetchone() is None
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_fresh_database_gets_current_schema(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    conn.execute("INSERT INTO film (title, fetched_at) VALUES ('x', ?)", (STUB,))


def test_migration_is_idempotent(tmp_path: Path) -> None:
    legacy(tmp_path / "t.db").close()
    db.connect(tmp_path / "t.db").close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT COUNT(*) FROM schema_version").fetchone()[0] == 1


def v1_db(path: Path) -> sqlite3.Connection:
    """A v1 database: current schema, version row 1, the three to-watch playlists."""
    conn = db.connect(path)
    conn.execute("UPDATE schema_version SET version = 1")
    conn.execute("DELETE FROM playlist")
    films = {}
    for name in ("a", "b", "c", "d", "e", "f"):
        films[name] = conn.execute(
            "INSERT INTO film (title, fetched_at) VALUES (?, ?)", (name, STUB)
        ).lastrowid
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (1, 'Watchlist', 'letterboxd', 'https://letterboxd.com/u/watchlist/')")
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (2, 'À voir', 'letterboxd', 'https://boxd.it/x')")
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (6, 'From seen sessions', 'local')")
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (7, 'Other', 'local')")
    rows = [
        (1, films["a"], 0),
        (2, films["b"], 0), (2, films["a"], 1), (2, films["c"], 2), (2, films["d"], 3),
        (6, films["e"], 0), (6, films["b"], 1),
        (7, films["f"], 0),
    ]
    conn.executemany(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
        [(p, f, pos, STUB) for p, f, pos in rows],
    )
    conn.execute("INSERT INTO diary_entry (film_id, watched_date, origin) VALUES (?, '2026-01-01', 'app')", (films["c"],))
    conn.execute("INSERT INTO seen_session_answer (film_id, status, answered_at) VALUES (?, 'seen', ?)", (films["d"], STUB))
    conn.commit()
    conn.close()
    db._schema_ready.clear()
    return films


def titles(conn, name: str) -> list[str]:
    return [r[0] for r in conn.execute(
        """SELECT f.title FROM playlist_entry e JOIN film f ON f.id = e.film_id
           JOIN playlist p ON p.id = e.playlist_id WHERE p.name = ? ORDER BY e.position""", (name,))]


def test_v2_merges_to_watch_lists(tmp_path: Path) -> None:
    v1_db(tmp_path / "t.db")
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["a", "b", "e"]
    assert [r[0] for r in conn.execute("SELECT name FROM playlist ORDER BY id")] == ["Watchlist", "Other"]
    assert titles(conn, "Other") == ["f"]
    wl = conn.execute("SELECT * FROM playlist WHERE name = 'Watchlist'").fetchone()
    assert (wl["source"], wl["source_url"], wl["remove_when_watched"]) == ("local", None, 1)
    positions = [r[0] for r in conn.execute(
        "SELECT position FROM playlist_entry WHERE playlist_id = ? ORDER BY position", (wl["id"],))]
    assert positions == [0, 1, 2]
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v2_is_idempotent(tmp_path: Path) -> None:
    v1_db(tmp_path / "t.db")
    db.connect(tmp_path / "t.db").close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["a", "b", "e"]


def test_v2_creates_watchlist_when_missing(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "new.db")
    rows = conn.execute("SELECT name, source, remove_when_watched FROM playlist").fetchall()
    assert [tuple(r) for r in rows] == [("Watchlist", "local", 1)]


def test_v2_keeps_abandoned_film_in_watchlist(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("UPDATE schema_version SET version = 1")
    conn.execute("DELETE FROM playlist")
    film = conn.execute(
        "INSERT INTO film (title, fetched_at) VALUES ('abandoned', ?)", (STUB,)
    ).lastrowid
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (2, 'À voir', 'letterboxd')")
    conn.execute(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (2, ?, 0, ?)",
        (film, STUB),
    )
    conn.execute(
        "INSERT INTO diary_entry (film_id, watched_date, origin, tags) VALUES (?, '2026-01-01', 'app', 'noir,abandoned')",
        (film,),
    )
    conn.commit()
    conn.close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["abandoned"]
    assert [r[0] for r in conn.execute("SELECT name FROM playlist")] == ["Watchlist"]


def test_v2_merges_extra_watchlist_playlists(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("UPDATE schema_version SET version = 1")
    conn.execute("DELETE FROM playlist")
    films = {}
    for name in ("a", "b", "c"):
        films[name] = conn.execute(
            "INSERT INTO film (title, fetched_at) VALUES (?, ?)", (name, STUB)
        ).lastrowid
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (1, 'Watchlist', 'letterboxd', 'https://boxd.it/1')")
    conn.execute("INSERT INTO playlist (id, name, source, source_url) VALUES (2, 'Watchlist', 'letterboxd', 'https://boxd.it/2')")
    conn.execute("INSERT INTO playlist (id, name, source) VALUES (3, 'À voir', 'letterboxd')")
    conn.executemany(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, 0, ?)",
        [(1, films["a"], STUB), (2, films["b"], STUB), (3, films["c"], STUB)],
    )
    conn.commit()
    conn.close()
    db._schema_ready.clear()
    conn = db.connect(tmp_path / "t.db")
    assert titles(conn, "Watchlist") == ["a", "b", "c"]
    assert [r[0] for r in conn.execute("SELECT name FROM playlist")] == ["Watchlist"]
    wl = conn.execute("SELECT * FROM playlist WHERE name = 'Watchlist'").fetchone()
    assert (wl["source"], wl["source_url"], wl["remove_when_watched"]) == ("local", None, 1)


def test_refuses_duplicate_tmdb_ids(tmp_path: Path) -> None:
    conn = legacy(tmp_path / "t.db")
    conn.execute("UPDATE film SET tmdb_id = 348 WHERE id = 2")
    conn.commit()
    conn.close()
    with pytest.raises(db.MigrationError, match="tmdb_id 348"):
        db.connect(tmp_path / "t.db")


def test_migration_tables_match_schema(tmp_path: Path) -> None:
    legacy(tmp_path / "a.db").close()
    migrated = db.connect(tmp_path / "a.db")
    fresh = db.connect(tmp_path / "b.db")
    shape = lambda c, t: [tuple(r)[1:6] for r in c.execute(f"PRAGMA table_info({t})")]
    for table in ("film", "diary_entry", "recommendation_item", "recommendation_exclusion", "seen_film", "recommendation_batch"):
        assert shape(migrated, table) == shape(fresh, table), table


class _SilentFailure:
    """Simulates libsql's executescript swallowing errors: the migration script applies nothing."""

    def __init__(self, inner: sqlite3.Connection) -> None:
        self._inner = inner

    def __getattr__(self, name: str):
        return getattr(self._inner, name)

    def executescript(self, script: str) -> None:
        if "film_new" in script:
            return
        self._inner.executescript(script)


def test_silent_migration_failure_raises(tmp_path: Path) -> None:
    conn = legacy(tmp_path / "t.db")
    proxy = _SilentFailure(conn)
    with pytest.raises(db.MigrationError, match="migration script did not apply; database unchanged"):
        db.migrate_v1(proxy)
    assert conn.execute("SELECT name FROM sqlite_master WHERE name = 'schema_version'").fetchone() is None


def test_v5_db_migrates_to_v6_with_device_table(tmp_path: Path) -> None:
    db.connect(tmp_path / "t.db").close()
    conn = db.connect(tmp_path / "t.db")
    conn.execute("UPDATE schema_version SET version = 5")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 6
    assert conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'device'").fetchone() is not None
    conn.execute(
        "INSERT INTO device (mac, name, updated_at) VALUES ('aa:bb:cc:dd:ee:ff', 'Salon', '2026-12-20T00:00:00+00:00')"
    )
    assert conn.execute("SELECT name FROM device WHERE mac = 'aa:bb:cc:dd:ee:ff'").fetchone()[0] == "Salon"
