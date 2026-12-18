import sqlite3
from pathlib import Path

import pytest

from tvhub import db
from tvhub.errors import DbUnreachable


@pytest.fixture(params=["sqlite", "libsql"])
def open_db(request):
    if request.param == "sqlite":
        return db.connect

    def _local_libsql(path: Path):
        conn = db._open_libsql(path, sync_url=None, auth_token=None)
        db.init_schema(conn)
        return conn

    return _local_libsql


def test_rows_behave_like_sqlite_rows(tmp_path: Path, open_db) -> None:
    conn = open_db(tmp_path / "t.db")
    with conn:
        cur = conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('x', 'X', '2026-01-01T00:00:00+00:00')"
        )
    film_id = cur.lastrowid
    row = conn.execute("SELECT id, title FROM film WHERE id = ?", (film_id,)).fetchone()
    assert row["title"] == "X"
    assert row[0] == film_id
    assert dict(row) == {"id": film_id, "title": "X"}
    fid, title = row
    assert (fid, title) == (film_id, "X")
    assert [r["title"] for r in conn.execute("SELECT title FROM film")] == ["X"]


def test_executemany_and_rollback(tmp_path: Path, open_db) -> None:
    conn = open_db(tmp_path / "t.db")
    with conn:
        conn.executemany("INSERT INTO service (id, name) VALUES (?, ?)", [("a", "A"), ("b", "B")])
    with pytest.raises(RuntimeError):
        with conn:
            conn.execute("INSERT INTO service (id, name) VALUES ('c', 'C')")
            raise RuntimeError("boom")
    assert [r["id"] for r in conn.execute("SELECT id FROM service ORDER BY id")] == ["a", "b"]


def test_cursor_lastrowid_is_snapshotted_per_execute(tmp_path: Path, open_db) -> None:
    conn = open_db(tmp_path / "t.db")
    with conn:
        first = conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('a', 'A', '2026-01-01T00:00:00+00:00')"
        )
        first_id = first.lastrowid
        conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('b', 'B', '2026-01-01T00:00:00+00:00')"
        )
        assert first.lastrowid == first_id
        playlist_cur = conn.execute(
            "INSERT INTO playlist (name, source, imported_at) VALUES ('P', 'letterboxd', '2026-01-01T00:00:00+00:00')"
        )
        playlist_id = playlist_cur.lastrowid
        f1 = conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('c', 'C', '2026-01-01T00:00:00+00:00')"
        ).lastrowid
        f2 = conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('d', 'D', '2026-01-01T00:00:00+00:00')"
        ).lastrowid
        conn.execute(
            "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, 0, ?)",
            (playlist_cur.lastrowid, f1, "2026-01-01T00:00:00+00:00"),
        )
        conn.execute(
            "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, 1, ?)",
            (playlist_cur.lastrowid, f2, "2026-01-01T00:00:00+00:00"),
        )
    assert [r["playlist_id"] for r in conn.execute("SELECT playlist_id FROM playlist_entry")] == [
        playlist_id, playlist_id,
    ]


def test_unreachable_turso_raises_db_unreachable(tmp_path: Path) -> None:
    from tvhub.config import TursoConfig

    with pytest.raises(DbUnreachable):
        db.connect(tmp_path / "r.db", TursoConfig(url="libsql://127.0.0.1:9", auth_token="x"))


def test_translate_maps_remote_unknown_error_to_db_unreachable() -> None:
    exc = db._translate(ValueError("Hrana: `stream error: baton expired`"), remote=True)
    assert isinstance(exc, DbUnreachable)


def test_translate_keeps_remote_sql_error_as_operational() -> None:
    exc = db._translate(ValueError("SQLite error: no such table: film"), remote=True)
    assert type(exc) is sqlite3.OperationalError


def test_translate_keeps_local_unknown_error_as_operational() -> None:
    exc = db._translate(ValueError("something unexpected"), remote=False)
    assert type(exc) is sqlite3.OperationalError


def test_translate_maps_constraint_failed_to_integrity_either_way() -> None:
    for remote in (False, True):
        exc = db._translate(ValueError("SQL error: constraint failed: UNIQUE"), remote=remote)
        assert isinstance(exc, sqlite3.IntegrityError)


def test_turso_schema_is_initialised_once_per_target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from tvhub.config import TursoConfig

    monkeypatch.setattr(db, "_schema_ready", set())
    real_open = db._open_libsql
    scripts = {"count": 0}

    class _Counting:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def executescript(self, script):
            scripts["count"] += 1
            return self._inner.executescript(script)

        def sync(self):
            pass

    monkeypatch.setattr(db, "_open_libsql", lambda path, sync_url, auth_token: _Counting(real_open(path, None, None)))
    path = tmp_path / "t.db"
    turso = TursoConfig(url="libsql://x", auth_token="t")
    conn = db.connect(path, turso)
    conn.close()
    conn = db.connect(path, turso)
    conn.close()
    assert scripts["count"] == 1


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


def test_foreign_keys_enforced(tmp_path: Path, open_db) -> None:
    conn = open_db(tmp_path / "t.db")
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(
                "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)"
                " VALUES (999, 'nope', 'open', 'playing', '2026-01-01T00:00:00+00:00', 'pending')"
            )


def test_session_status_is_constrained(tmp_path: Path, open_db) -> None:
    conn = open_db(tmp_path / "t.db")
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
