import sqlite3
import threading
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any

from .config import TursoConfig
from .errors import DbUnreachable

SCHEMA = """
CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS service (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    roku_channel_id TEXT,
    subscribed INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 1000
);
CREATE TABLE IF NOT EXISTS device (
    mac TEXT PRIMARY KEY,
    name TEXT,
    location TEXT,
    model TEXT,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_link (
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    content_id TEXT NOT NULL,
    media_type TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('auto', 'manual')),
    verified_at TEXT,
    PRIMARY KEY (film_id, service_id, source)
);
CREATE TABLE IF NOT EXISTS diary_entry (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review_text TEXT,
    tags TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('app', 'letterboxd')),
    lb_sync_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (lb_sync_state IN ('pending', 'syncing', 'synced', 'failed', 'dirty', 'deleted')),
    lb_entry_id TEXT,
    lb_claimed_at TEXT,
    lb_synced_at TEXT,
    lb_error TEXT
);
CREATE TABLE IF NOT EXISTS play_session (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    plan TEXT NOT NULL CHECK (plan IN ('deep_link', 'search', 'open')),
    status TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'unfinished', 'not_watched')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    last_position_s INTEGER,
    duration_s INTEGER,
    launch_check TEXT NOT NULL CHECK (launch_check IN ('pending', 'ok', 'failed')),
    diary_entry_id INTEGER REFERENCES diary_entry(id)
);
CREATE TABLE IF NOT EXISTS playlist (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    source TEXT NOT NULL CHECK (source IN ('local', 'letterboxd')),
    source_url TEXT,
    imported_at TEXT,
    remove_when_watched INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS playlist_entry (
    playlist_id INTEGER NOT NULL REFERENCES playlist(id),
    film_id INTEGER NOT NULL REFERENCES film(id),
    position INTEGER NOT NULL,
    added_at TEXT NOT NULL,
    note TEXT,
    PRIMARY KEY (playlist_id, film_id)
);

CREATE TABLE IF NOT EXISTS toutv_title (
    kind TEXT NOT NULL CHECK (kind IN ('film', 'serie')),
    slug TEXT NOT NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    info TEXT NOT NULL,
    tier TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    image_url TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (kind, slug)
);
DROP TABLE IF EXISTS toutv_film;
CREATE TABLE IF NOT EXISTS recommendation_batch (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    model TEXT,
    error TEXT,
    note TEXT,
    stats TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_item (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES recommendation_batch(id),
    position INTEGER NOT NULL,
    film_id INTEGER NOT NULL REFERENCES film(id),
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    available TEXT,
    source TEXT NOT NULL CHECK (source IN ('llm', 'letterboxd', 'tmdb', 'both')),
    score REAL NOT NULL,
    pool_score REAL,
    llm_confidence REAL,
    reason TEXT NOT NULL DEFAULT '',
    feedback TEXT CHECK (feedback IN ('seen', 'not_seen', 'dismissed')),
    feedback_at TEXT,
    slot TEXT CHECK (slot IN ('new', 'gem', 'classic')),
    taste_score REAL,
    director_boost REAL,
    llm_rank_score REAL,
    vote_average REAL,
    vote_count INTEGER,
    feedback_reason TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak')),
    genre_penalty REAL
);
CREATE TABLE IF NOT EXISTS recommendation_exclusion (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    kind TEXT NOT NULL CHECK (kind IN ('seen', 'not_seen', 'dismissed', 'shown')),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE TABLE IF NOT EXISTS seen_film (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    source TEXT NOT NULL,
    added_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen_session_answer (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    status TEXT NOT NULL CHECK (status IN ('seen', 'abandoned', 'vague', 'not_seen', 'want')),
    answered_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tmdb_meta (
    tmdb_id INTEGER PRIMARY KEY,
    directors TEXT NOT NULL,
    cast_members TEXT NOT NULL,
    keywords TEXT NOT NULL,
    genres TEXT NOT NULL,
    release_date TEXT,
    vote_average REAL NOT NULL,
    vote_count INTEGER NOT NULL,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
"""


SCHEMA_VERSION = 6

_MERGED_INTO_WATCHLIST = ("À voir", "From seen sessions")

_V3_COLUMNS = (
    ("recommendation_item", "slot", "TEXT CHECK (slot IN ('new', 'gem', 'classic'))"),
    ("recommendation_item", "taste_score", "REAL"),
    ("recommendation_item", "director_boost", "REAL"),
    ("recommendation_item", "llm_rank_score", "REAL"),
    ("recommendation_item", "vote_average", "REAL"),
    ("recommendation_item", "vote_count", "INTEGER"),
    ("recommendation_batch", "stats", "TEXT"),
)


def migrate_v3(conn: Any) -> None:
    """Add recommendation engine v2 item columns and batch stats (issue #94)."""
    for table, column, decl in _V3_COLUMNS:
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("UPDATE schema_version SET version = 3")


def migrate_v4(conn: Any) -> None:
    """Add TOU.TV card art (issue #85); clear the cache so the next read refetches it with art."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(toutv_title)").fetchall()}
    if "image_url" not in existing:
        conn.execute("ALTER TABLE toutv_title ADD COLUMN image_url TEXT NOT NULL DEFAULT ''")
    conn.execute("DELETE FROM toutv_title")
    conn.execute("UPDATE schema_version SET version = 4")


_V5_COLUMNS = (
    ("recommendation_item", "feedback_reason", "TEXT CHECK (feedback_reason IN ('known', 'genre', 'weak'))"),
    ("recommendation_item", "genre_penalty", "REAL"),
)


def migrate_v5(conn: Any) -> None:
    """Add the Not interested reason and the genre penalty score part (issue #94 slice 3)."""
    for table, column, decl in _V5_COLUMNS:
        existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")
    conn.execute("UPDATE schema_version SET version = 5")


def migrate_v6(conn: Any) -> None:
    """Add the device table for backend-stored device records (issue #122)."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS device (
            mac TEXT PRIMARY KEY,
            name TEXT,
            location TEXT,
            model TEXT,
            updated_at TEXT NOT NULL
        )"""
    )
    conn.execute("UPDATE schema_version SET version = 6")


class MigrationError(Exception):
    pass


_MIGRATE_V1 = """
PRAGMA foreign_keys = OFF;
BEGIN;
INSERT INTO film (letterboxd_slug, title, year, fetched_at)
  SELECT e.slug, e.title, e.year, '1970-01-01T00:00:00+00:00' FROM recommendation_exclusion e
  WHERE NOT EXISTS (SELECT 1 FROM film f WHERE f.letterboxd_slug = e.slug);
INSERT INTO film (letterboxd_slug, title, year, fetched_at)
  SELECT s.slug, s.title, s.year, '1970-01-01T00:00:00+00:00' FROM seen_film s
  WHERE NOT EXISTS (SELECT 1 FROM film f WHERE f.letterboxd_slug = s.slug);
INSERT INTO film (letterboxd_slug, title, year, fetched_at)
  SELECT i.letterboxd_slug, i.title, i.year, '1970-01-01T00:00:00+00:00' FROM recommendation_item i
  WHERE i.film_id IS NULL
    AND i.id = (SELECT MIN(i2.id) FROM recommendation_item i2
                WHERE i2.film_id IS NULL AND i2.letterboxd_slug = i.letterboxd_slug)
    AND NOT EXISTS (SELECT 1 FROM film f WHERE f.letterboxd_slug = i.letterboxd_slug);

CREATE TABLE film_new (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL
);
INSERT INTO film_new (id, title, year, poster_url, runtime, director, tmdb_id, justwatch_id, letterboxd_slug, fetched_at)
  SELECT id, title, year, poster_url, runtime, director, tmdb_id, justwatch_id, letterboxd_slug, fetched_at FROM film;
DROP TABLE film;
ALTER TABLE film_new RENAME TO film;

CREATE TABLE diary_entry_new (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review_text TEXT,
    tags TEXT,
    origin TEXT NOT NULL CHECK (origin IN ('app', 'letterboxd')),
    lb_sync_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (lb_sync_state IN ('pending', 'syncing', 'synced', 'failed', 'dirty', 'deleted')),
    lb_entry_id TEXT,
    lb_claimed_at TEXT,
    lb_synced_at TEXT,
    lb_error TEXT
);
INSERT INTO diary_entry_new (id, film_id, watched_date, rating, liked, rewatch, review_text, tags, origin,
                             lb_sync_state, lb_entry_id, lb_synced_at)
  SELECT id, film_id, watched_date, rating, liked, rewatch, review_text, tags, origin,
         CASE post_state WHEN 'posted' THEN 'synced' WHEN 'failed' THEN 'failed' ELSE 'pending' END,
         letterboxd_url, synced_at
  FROM diary_entry;
DROP TABLE diary_entry;
ALTER TABLE diary_entry_new RENAME TO diary_entry;

CREATE TABLE recommendation_item_new (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES recommendation_batch(id),
    position INTEGER NOT NULL,
    film_id INTEGER NOT NULL REFERENCES film(id),
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    available TEXT,
    source TEXT NOT NULL CHECK (source IN ('llm', 'letterboxd', 'tmdb', 'both')),
    score REAL NOT NULL,
    pool_score REAL,
    llm_confidence REAL,
    reason TEXT NOT NULL DEFAULT '',
    feedback TEXT CHECK (feedback IN ('seen', 'not_seen', 'dismissed')),
    feedback_at TEXT
);
INSERT INTO recommendation_item_new (id, batch_id, position, film_id, title, year, poster_url, available, source,
                                     score, pool_score, llm_confidence, reason, feedback, feedback_at)
  SELECT i.id, i.batch_id, i.position, COALESCE(i.film_id, f.id), i.title, i.year, i.poster_url, i.available,
         i.source, i.score, i.lbd_score, i.llm_confidence, i.reason, i.feedback, i.feedback_at
  FROM recommendation_item i LEFT JOIN film f ON f.letterboxd_slug = i.letterboxd_slug;
DROP TABLE recommendation_item;
ALTER TABLE recommendation_item_new RENAME TO recommendation_item;

CREATE TABLE recommendation_exclusion_new (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    kind TEXT NOT NULL CHECK (kind IN ('seen', 'not_seen', 'dismissed', 'shown')),
    created_at TEXT NOT NULL,
    expires_at TEXT
);
INSERT INTO recommendation_exclusion_new (film_id, kind, created_at, expires_at)
  SELECT f.id, e.kind, e.created_at, e.expires_at FROM recommendation_exclusion e
  JOIN film f ON f.letterboxd_slug = e.slug;
DROP TABLE recommendation_exclusion;
ALTER TABLE recommendation_exclusion_new RENAME TO recommendation_exclusion;

CREATE TABLE seen_film_new (
    film_id INTEGER PRIMARY KEY REFERENCES film(id),
    source TEXT NOT NULL,
    added_at TEXT NOT NULL
);
INSERT INTO seen_film_new (film_id, source, added_at)
  SELECT f.id, s.source, s.added_at FROM seen_film s JOIN film f ON f.letterboxd_slug = s.slug;
DROP TABLE seen_film;
ALTER TABLE seen_film_new RENAME TO seen_film;

ALTER TABLE recommendation_batch ADD COLUMN note TEXT;
DROP TABLE IF EXISTS import_run;
CREATE TABLE schema_version (version INTEGER NOT NULL);
INSERT INTO schema_version (version) VALUES (1);
COMMIT;
PRAGMA foreign_keys = ON;
"""


def _table_exists(conn: Any, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def _check_unique(conn: Any, column: str) -> None:
    dupes = conn.execute(
        f"SELECT {column}, COUNT(*) FROM film WHERE {column} IS NOT NULL GROUP BY {column} HAVING COUNT(*) > 1"
    ).fetchall()
    if dupes:
        listing = ", ".join(f"{column} {row[0]} ({row[1]} films)" for row in dupes)
        raise MigrationError(f"cannot make {column} unique: {listing}. Merge those films first.")


def _migration_applied(conn: Any) -> bool:
    if not _table_exists(conn, "schema_version"):
        return False
    row = conn.execute("SELECT version FROM schema_version").fetchone()
    if row is None or row[0] < 1:
        return False
    for info in conn.execute("PRAGMA table_info(film)").fetchall():
        if info[1] == "letterboxd_slug":
            return info[3] == 0
    return False


def migrate_v2(conn: Any) -> None:
    """Merge the to-watch playlists into Watchlist; Watchlist becomes local and drops watched films."""
    from .library import WATCHLIST  # library imports db; keep the import local

    row = conn.execute("SELECT id FROM playlist WHERE name = ? ORDER BY id LIMIT 1", (WATCHLIST,)).fetchone()
    target = row[0] if row else conn.execute(
        "INSERT INTO playlist (name, source) VALUES (?, 'local')", (WATCHLIST,)
    ).lastrowid
    watched = """SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted'
                 AND (tags IS NULL OR ',' || tags || ',' NOT LIKE '%,abandoned,%')
                 UNION SELECT film_id FROM seen_film
                 UNION SELECT film_id FROM seen_session_answer WHERE status = 'seen'"""
    sources = [target] + [
        r[0] for name in (WATCHLIST, *_MERGED_INTO_WATCHLIST)
        for r in conn.execute("SELECT id FROM playlist WHERE name = ? AND id != ? ORDER BY id", (name, target))
    ]
    order: list[tuple[int, str]] = []
    seen: set[int] = set()
    for pid in sources:
        for film_id, added_at in conn.execute(
            f"""SELECT film_id, added_at FROM playlist_entry WHERE playlist_id = ?
                AND film_id NOT IN ({watched}) ORDER BY position, rowid""", (pid,)
        ).fetchall():
            if film_id not in seen:
                seen.add(film_id)
                order.append((film_id, added_at))
    old = sources[1:]
    conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (target,))
    for pid in old:
        conn.execute("DELETE FROM playlist_entry WHERE playlist_id = ?", (pid,))
        conn.execute("DELETE FROM playlist WHERE id = ?", (pid,))
    conn.executemany(
        "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
        [(target, film_id, i, added_at) for i, (film_id, added_at) in enumerate(order)],
    )
    conn.execute(
        "UPDATE playlist SET source = 'local', source_url = NULL, remove_when_watched = 1 WHERE id = ?", (target,)
    )
    conn.execute("UPDATE schema_version SET version = 2")


def migrate_v1(conn: Any) -> None:
    for column in ("tmdb_id", "justwatch_id"):
        _check_unique(conn, column)
    try:
        conn.executescript(_MIGRATE_V1)
    except Exception:
        conn.rollback()
        raise
    if not _migration_applied(conn):
        raise MigrationError("migration script did not apply; database unchanged")
    problems = conn.execute("PRAGMA foreign_key_check").fetchall()
    if problems:
        raise MigrationError(f"foreign key check failed after migration: {[tuple(p) for p in problems][:10]}")


# Substrings of libsql exception messages (lower-cased), from the Task 1 findings.
_SQL_ERROR_MARKERS = ("constraint failed",)
_NETWORK_ERROR_MARKERS = (
    "sync error", "dispatch error", "tcp connect", "connection refused", "connection reset",
    "timed out", "dns", "jwt", "unauthorized", "status=401", "status=403", "status=5",
)


def init_schema(conn: Any) -> None:
    if _table_exists(conn, "film") and not _table_exists(conn, "schema_version"):
        migrate_v1(conn)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute("INSERT INTO schema_version (version) SELECT 1 WHERE NOT EXISTS (SELECT 1 FROM schema_version)")
    version = conn.execute("SELECT version FROM schema_version").fetchone()[0]
    if version < 2:
        migrate_v2(conn)
    if version < 3:
        migrate_v3(conn)
    if version < 4:
        migrate_v4(conn)
    if version < 5:
        migrate_v5(conn)
    if version < 6:
        migrate_v6(conn)
    conn.commit()


_schema_ready: set[tuple[str, str]] = set()


def connect(path: Path, turso: TursoConfig | None = None) -> "sqlite3.Connection | LibsqlConnection":
    path.parent.mkdir(parents=True, exist_ok=True)
    if turso is None:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        init_schema(conn)
        return conn
    conn = _open_libsql(path, turso.url, turso.auth_token)
    conn.sync()
    # Schema setup runs once per target per process: each statement reaches the Turso primary
    # (~120 ms per PRAGMA), and the migration script toggles foreign keys itself.
    key = (str(path.resolve()), turso.url)
    if key not in _schema_ready:
        init_schema(conn)
        _schema_ready.add(key)
    return conn


class Row:
    """Read-only row matching the parts of sqlite3.Row that tvhub uses."""

    __slots__ = ("_index", "_values")

    def __init__(self, index: dict[str, int], values: Sequence[Any]) -> None:
        self._index = index
        self._values = tuple(values)

    def __getitem__(self, key: int | str) -> Any:
        return self._values[self._index[key] if isinstance(key, str) else key]

    def keys(self) -> list[str]:
        return list(self._index)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def _translate(exc: Exception, remote: bool) -> Exception:
    message = str(exc).lower()
    if any(m in message for m in _SQL_ERROR_MARKERS):
        return sqlite3.IntegrityError(str(exc))
    if any(m in message for m in _NETWORK_ERROR_MARKERS):
        return DbUnreachable(str(exc))
    # Remote statements fail for network reasons far more often than SQL ones, and the primary
    # prefixes genuine SQL errors with "SQLite error:".
    if remote and "sqlite error:" not in message:
        return DbUnreachable(str(exc))
    return sqlite3.OperationalError(str(exc))


class _Cursor:
    def __init__(self, raw: Any, call: Any) -> None:
        self._raw = raw
        self._call = call
        description = call(lambda: raw.description)
        names = [d[0] for d in (description or ())]
        self._index = {name: i for i, name in enumerate(names)}
        # libsql tracks lastrowid on the connection, so snapshot it at execute() like sqlite3 does.
        self._lastrowid = call(lambda: raw.lastrowid)
        self._rowcount = call(lambda: raw.rowcount)

    @property
    def lastrowid(self) -> int | None:
        return self._lastrowid

    @property
    def rowcount(self) -> int:
        return self._rowcount

    def fetchone(self) -> Row | None:
        values = self._call(self._raw.fetchone)
        return None if values is None else Row(self._index, values)

    def fetchall(self) -> list[Row]:
        return [Row(self._index, v) for v in self._call(self._raw.fetchall)]

    def __iter__(self) -> Iterator[Row]:
        return iter(self.fetchall())


# One write transaction at a time per process. Concurrent request threads (e.g. the phone polling
# during a refresh) otherwise contend for the Turso primary's write lock, and the primary rolls back
# whichever interactive transaction waits too long ("stream was idle for too long").
_TRANSACTION_LOCK = threading.RLock()


class LibsqlConnection:
    def __init__(self, raw: Any, remote: bool = False) -> None:
        self._raw = raw
        self._remote = remote

    def _call(self, fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except (sqlite3.Error, DbUnreachable):
            raise
        except Exception as exc:  # libsql raises its own classes; translate them once, here
            raise _translate(exc, self._remote) from exc

    def sync(self) -> None:
        try:
            self._raw.sync()
        except Exception as exc:
            raise DbUnreachable(str(exc)) from exc

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _Cursor:
        return _Cursor(self._call(self._raw.execute, sql, tuple(params)), self._call)

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> None:
        self._call(self._raw.executemany, sql, [tuple(p) for p in seq])

    def executescript(self, script: str) -> None:
        self._call(self._raw.executescript, script)

    def commit(self) -> None:
        self._call(self._raw.commit)

    def rollback(self) -> None:
        self._call(self._raw.rollback)

    def close(self) -> None:
        self._call(self._raw.close)

    def __enter__(self) -> "LibsqlConnection":
        _TRANSACTION_LOCK.acquire()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if exc_type is None:
                self.commit()
                return
            # The primary may already have rolled the transaction back (e.g. stream idle timeout);
            # a failing rollback must not replace the error that caused it.
            try:
                self.rollback()
            except (sqlite3.Error, DbUnreachable):
                pass
        finally:
            _TRANSACTION_LOCK.release()


def _open_libsql(path: Path, sync_url: str | None, auth_token: str | None) -> LibsqlConnection:
    import libsql  # only needed in Turso mode and by its tests

    try:
        if sync_url is None:
            raw = libsql.connect(str(path))
        else:
            raw = libsql.connect(str(path), sync_url=sync_url, auth_token=auth_token)
    except Exception as exc:
        raise DbUnreachable(str(exc)) from exc
    return LibsqlConnection(raw, remote=sync_url is not None)
