import sqlite3
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import TursoConfig
from .errors import DbUnreachable
from .syncstate import SyncState

_SYNC_STATES_SQL = ", ".join(f"'{s.value}'" for s in SyncState)

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    backdrop_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL,
    youtube_video_id TEXT,
    youtube_checked_at TEXT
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
        CHECK (lb_sync_state IN ({_SYNC_STATES_SQL})),
    lb_entry_id TEXT,
    lb_claimed_at TEXT,
    lb_synced_at TEXT,
    lb_error TEXT
);
CREATE TABLE IF NOT EXISTS play_session (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT REFERENCES service(id),
    plan TEXT NOT NULL CHECK (plan IN ('deep_link', 'search', 'open')),
    status TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'unfinished', 'not_watched')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    last_position_s INTEGER,
    duration_s INTEGER,
    launch_check TEXT NOT NULL CHECK (launch_check IN ('pending', 'ok', 'failed')),
    diary_entry_id INTEGER REFERENCES diary_entry(id),
    manual INTEGER NOT NULL DEFAULT 0,  -- matched by hand ("Match a film"), not launched by tvhub
    channel_id TEXT  -- the Roku channel the session is matched to; NULL only for legacy rows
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
    tmdb_id INTEGER,
    year INTEGER,
    poster_url TEXT,
    PRIMARY KEY (kind, slug)
);
CREATE TABLE IF NOT EXISTS recommendation_batch (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('running', 'ok', 'failed')),
    model TEXT,
    error TEXT,
    note TEXT,
    stats TEXT,
    mood TEXT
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
    ranker_fit REAL,
    vote_average REAL,
    vote_count INTEGER,
    feedback_reason TEXT CHECK (feedback_reason IN ('known', 'weak'))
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
    fetched_at TEXT NOT NULL,
    overview TEXT,
    runtime INTEGER,
    countries TEXT
);
CREATE TABLE IF NOT EXISTS recommendation_pool (
    film_id         INTEGER PRIMARY KEY REFERENCES film(id),
    tmdb_id         INTEGER,
    title           TEXT NOT NULL,
    year            INTEGER,
    slot            TEXT NOT NULL CHECK (slot IN ('new','gem','classic')),
    source          TEXT NOT NULL CHECK (source IN ('llm','tmdb','both')),
    taste_score     REAL,
    code_score      REAL NOT NULL,
    reason          TEXT,
    available       TEXT,
    gathered_at     TEXT NOT NULL,
    pool            TEXT NOT NULL DEFAULT 'normal' CHECK (pool IN ('normal','mood'))
);
CREATE TABLE IF NOT EXISTS film_offer (
    justwatch_id    TEXT PRIMARY KEY,
    offers          TEXT NOT NULL,
    details         TEXT,
    rentals         TEXT,
    fetched_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tmdb_miss (
    key             TEXT PRIMARY KEY,
    fetched_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_refill (
    id              INTEGER PRIMARY KEY,
    created_at      TEXT NOT NULL,
    candidates      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reco_version (
    version    INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    model      TEXT,
    metrics    TEXT
);
CREATE TABLE IF NOT EXISTS reco_active (
    id      INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL REFERENCES reco_version(version)
);
CREATE TABLE IF NOT EXISTS ranker_model (
    version    INTEGER PRIMARY KEY REFERENCES reco_version(version),
    model      TEXT NOT NULL,
    metrics    TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS film_neighbor (
    tmdb_id INTEGER PRIMARY KEY,
    crowd   BLOB,
    content BLOB
);
CREATE TABLE IF NOT EXISTS film_embedding (
    tmdb_id INTEGER PRIMARY KEY,
    vector  BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS recommendation_mood (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    prompt       TEXT NOT NULL,
    once         INTEGER NOT NULL DEFAULT 0,
    parsed_json  TEXT,
    loosened_json TEXT NOT NULL DEFAULT '[]',
    status       TEXT NOT NULL CHECK (status IN ('parsing', 'filling', 'ok', 'error')),
    error        TEXT,
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL);
"""


SCHEMA_VERSION = 22


def _migrate_v7(conn: Any) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS recommendation_pool (
            film_id         INTEGER PRIMARY KEY REFERENCES film(id),
            tmdb_id         INTEGER,
            title           TEXT NOT NULL,
            year            INTEGER,
            slot            TEXT NOT NULL CHECK (slot IN ('new','gem','classic')),
            source          TEXT NOT NULL CHECK (source IN ('llm','tmdb','both')),
            taste_score     REAL,
            director_boost  REAL,
            genre_penalty   REAL,
            code_score      REAL NOT NULL,
            llm_rank_score  REAL,
            reason          TEXT,
            available       TEXT,
            gathered_at     TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS film_offer (
            justwatch_id    TEXT PRIMARY KEY,
            offers          TEXT NOT NULL,
            details         TEXT,
            fetched_at      TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS tmdb_miss (
            key             TEXT PRIMARY KEY,
            fetched_at      TEXT NOT NULL
        );
        -- Clean up the v6 one-shot model so the pool starts fresh: the old 15-card
        -- batches/items would otherwise surface as a stale "chunk" and block the
        -- surface-on-drain flow. User intent survives in recommendation_exclusion
        -- (seen/dismissed are permanent, not_seen is 30-day) and seen_film/diary_entry;
        -- only the transient 'shown' rows (re-issued at 14 days on surface) are dropped.
        DELETE FROM recommendation_item;
        DELETE FROM recommendation_batch;
        DELETE FROM recommendation_exclusion WHERE kind = 'shown';
        UPDATE schema_version SET version = 7;
        """
    )


def _migrate_v8(conn: Any) -> None:
    """Drop the "Not my genre" penalty: no genre_penalty column, no 'genre' reason."""
    # SCHEMA runs before migrations and creates the pool in its current shape, which v22 slimmed.
    _add_columns(conn, "recommendation_pool", (("director_boost", "REAL"), ("llm_rank_score", "REAL")))
    conn.executescript(
        """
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
            feedback_at TEXT,
            slot TEXT CHECK (slot IN ('new', 'gem', 'classic')),
            taste_score REAL,
            director_boost REAL,
            llm_rank_score REAL,
            vote_average REAL,
            vote_count INTEGER,
            feedback_reason TEXT CHECK (feedback_reason IN ('known', 'weak'))
        );
        INSERT INTO recommendation_item_new
            (id, batch_id, position, film_id, title, year, poster_url, available, source, score,
             pool_score, llm_confidence, reason, feedback, feedback_at, slot, taste_score,
             director_boost, llm_rank_score, vote_average, vote_count, feedback_reason)
        SELECT id, batch_id, position, film_id, title, year, poster_url, available, source, score,
               pool_score, llm_confidence, reason, feedback, feedback_at, slot, taste_score,
               director_boost, llm_rank_score, vote_average, vote_count,
               CASE WHEN feedback_reason = 'genre' THEN NULL ELSE feedback_reason END
        FROM recommendation_item;
        DROP TABLE recommendation_item;
        ALTER TABLE recommendation_item_new RENAME TO recommendation_item;

        -- The old code_score already had the genre penalty subtracted; restore it before
        -- dropping the column so banked pool entries keep their real score.
        UPDATE recommendation_pool
           SET code_score = CASE WHEN taste_score IS NOT NULL
                                 THEN MIN(100.0, taste_score + COALESCE(director_boost, 0.0))
                                 ELSE code_score END;
        CREATE TABLE recommendation_pool_new (
            film_id         INTEGER PRIMARY KEY REFERENCES film(id),
            tmdb_id         INTEGER,
            title           TEXT NOT NULL,
            year            INTEGER,
            slot            TEXT NOT NULL CHECK (slot IN ('new','gem','classic')),
            source          TEXT NOT NULL CHECK (source IN ('llm','tmdb','both')),
            taste_score     REAL,
            director_boost  REAL,
            code_score      REAL NOT NULL,
            llm_rank_score  REAL,
            reason          TEXT,
            available       TEXT,
            gathered_at     TEXT NOT NULL
        );
        INSERT INTO recommendation_pool_new
            (film_id, tmdb_id, title, year, slot, source, taste_score, director_boost,
             code_score, llm_rank_score, reason, available, gathered_at)
        SELECT film_id, tmdb_id, title, year, slot, source, taste_score, director_boost,
               code_score, llm_rank_score, reason, available, gathered_at
        FROM recommendation_pool;
        DROP TABLE recommendation_pool;
        ALTER TABLE recommendation_pool_new RENAME TO recommendation_pool;
        UPDATE schema_version SET version = 8;
        """
    )


def _add_columns(conn: Any, table: str, columns: Sequence[tuple[str, str]]) -> None:
    """Add missing columns; SCHEMA's CREATE TABLE already has them on databases created by current code."""
    existing = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    for column, sql_type in columns:
        if column not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}")


def _migrate_v9(conn: Any) -> None:
    """Flag hand-matched sessions; older ones can't be told apart, so they stay unflagged."""
    _add_columns(conn, "play_session", (("manual", "INTEGER NOT NULL DEFAULT 0"),))
    conn.execute("UPDATE schema_version SET version = 9")


def _migrate_v10(conn: Any) -> None:
    """Finish unfinished sessions of films logged on or after the session started (#148)."""
    conn.execute(
        "UPDATE play_session SET status = 'finished', ended_at = COALESCE(ended_at, started_at) "
        "WHERE status = 'unfinished' AND EXISTS (SELECT 1 FROM diary_entry d "
        "WHERE d.film_id = play_session.film_id AND d.watched_date >= substr(play_session.started_at, 1, 10))"
    )
    conn.execute("UPDATE schema_version SET version = 10")


def _migrate_v11(conn: Any) -> None:
    """Also finish open sessions of logged films, allowing a day for UTC start vs local diary date (#148)."""
    conn.execute(
        "UPDATE play_session SET status = 'finished', ended_at = COALESCE(ended_at, started_at) "
        "WHERE status IN ('playing', 'unfinished') AND EXISTS (SELECT 1 FROM diary_entry d "
        "WHERE d.film_id = play_session.film_id AND d.watched_date >= date(play_session.started_at, '-1 day'))"
    )
    conn.execute("UPDATE schema_version SET version = 11")


def _migrate_v12(conn: Any) -> None:
    """Link matched TOU.TV films to their TMDB id, year and poster."""
    _add_columns(conn, "toutv_title", (("tmdb_id", "INTEGER"), ("year", "INTEGER"), ("poster_url", "TEXT")))
    conn.execute("UPDATE schema_version SET version = 12")


def _migrate_v13(conn: Any) -> None:
    """Store the matched Roku channel on each session and let `service_id` be NULL.

    A "Match a film" on an app tvhub does not track has no `service` row to point at (#134), so the
    session now carries its own `channel_id` and the service becomes optional. Existing rows copy
    their service's channel over.
    """
    conn.executescript(
        """
        CREATE TABLE play_session_new (
            id INTEGER PRIMARY KEY,
            film_id INTEGER NOT NULL REFERENCES film(id),
            service_id TEXT REFERENCES service(id),
            plan TEXT NOT NULL CHECK (plan IN ('deep_link', 'search', 'open')),
            status TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'unfinished', 'not_watched')),
            started_at TEXT NOT NULL,
            ended_at TEXT,
            last_position_s INTEGER,
            duration_s INTEGER,
            launch_check TEXT NOT NULL CHECK (launch_check IN ('pending', 'ok', 'failed')),
            diary_entry_id INTEGER REFERENCES diary_entry(id),
            manual INTEGER NOT NULL DEFAULT 0,
            channel_id TEXT
        );
        INSERT INTO play_session_new
            (id, film_id, service_id, plan, status, started_at, ended_at, last_position_s,
             duration_s, launch_check, diary_entry_id, manual, channel_id)
        SELECT s.id, s.film_id, s.service_id, s.plan, s.status, s.started_at, s.ended_at, s.last_position_s,
               s.duration_s, s.launch_check, s.diary_entry_id, s.manual, sv.roku_channel_id
        FROM play_session s LEFT JOIN service sv ON sv.id = s.service_id;
        DROP TABLE play_session;
        ALTER TABLE play_session_new RENAME TO play_session;
        UPDATE schema_version SET version = 13;
        """
    )


def _migrate_v14(conn: Any) -> None:
    """Add the film's TMDB backdrop: NULL until fetched, '' when TMDB has none (#171)."""
    _add_columns(conn, "film", (("backdrop_url", "TEXT"),))
    conn.execute("UPDATE schema_version SET version = 14")


def _migrate_v15(conn: Any) -> None:
    """Cache each film's rent/buy offers next to its streaming offers (#44); NULL until refetched."""
    _add_columns(conn, "film_offer", (("rentals", "TEXT"),))
    conn.execute("UPDATE schema_version SET version = 15")


def _migrate_v16(conn: Any) -> None:
    """Cache each film's YouTube store video: '' when YouTube has none; NULL until checked."""
    _add_columns(conn, "film", (("youtube_video_id", "TEXT"), ("youtube_checked_at", "TEXT")))
    conn.execute("UPDATE schema_version SET version = 16")


def _migrate_v17(conn: Any) -> None:
    """Log each refill's gathered TMDB ids, before exclusions, to measure pool freshness (#188); table comes from SCHEMA."""
    conn.execute("UPDATE schema_version SET version = 17")


def _migrate_v18(conn: Any) -> None:
    """v3 recommendation artifacts (tables come from SCHEMA) and TMDB overviews for embeddings."""
    _add_columns(conn, "tmdb_meta", (("overview", "TEXT"),))
    conn.execute("UPDATE schema_version SET version = 18")


def _migrate_v19(conn: Any) -> None:
    """Store one active set of recommendations rows instead of a versioned snapshot per build."""
    if "version" in {r[1] for r in conn.execute("PRAGMA table_info(film_neighbor)").fetchall()}:
        conn.executescript(
            """
            DROP TABLE IF EXISTS film_neighbor_new;
            CREATE TABLE film_neighbor_new (
                tmdb_id INTEGER PRIMARY KEY,
                crowd   BLOB,
                content BLOB
            );
            INSERT INTO film_neighbor_new (tmdb_id, crowd, content)
            SELECT n.tmdb_id, n.crowd, n.content
            FROM film_neighbor n JOIN reco_active a ON a.version = n.version;
            DROP TABLE film_neighbor;
            ALTER TABLE film_neighbor_new RENAME TO film_neighbor;
            """
        )
    if "version" in {r[1] for r in conn.execute("PRAGMA table_info(film_embedding)").fetchall()}:
        conn.executescript(
            """
            DROP TABLE IF EXISTS film_embedding_new;
            CREATE TABLE film_embedding_new (
                tmdb_id INTEGER PRIMARY KEY,
                vector  BLOB NOT NULL
            );
            INSERT INTO film_embedding_new (tmdb_id, vector)
            SELECT e.tmdb_id, e.vector
            FROM film_embedding e JOIN reco_active a ON a.version = e.version;
            DROP TABLE film_embedding;
            ALTER TABLE film_embedding_new RENAME TO film_embedding;
            """
        )
    conn.execute("UPDATE schema_version SET version = 19")


def _migrate_v20(conn: Any) -> None:
    """Store fitted ranker models and each recommendation row's ranker score (#192)."""
    conn.execute(
        """CREATE TABLE IF NOT EXISTS ranker_model (
               version INTEGER PRIMARY KEY REFERENCES reco_version(version),
               model TEXT NOT NULL,
               metrics TEXT NOT NULL,
               created_at TEXT NOT NULL
           )"""
    )
    _add_columns(conn, "recommendation_item", (("ranker_fit", "REAL"),))
    conn.execute("UPDATE schema_version SET version = 20")


def _migrate_v21(conn: Any) -> None:
    """Mood prompt state, mood pool rows, batch mood tag, and runtime/country metadata (#194)."""
    _add_columns(conn, "recommendation_pool", (("pool", "TEXT NOT NULL DEFAULT 'normal'"),))
    _add_columns(conn, "recommendation_batch", (("mood", "TEXT"),))
    _add_columns(conn, "tmdb_meta", (("runtime", "INTEGER"), ("countries", "TEXT")))
    conn.execute("UPDATE schema_version SET version = 21")


def _migrate_v22(conn: Any) -> None:
    """Drop director_boost and llm_rank_score: neither feeds the score since the learned ranker (#195)."""
    # SCHEMA runs before migrations, so a table it just created already lacks the columns.
    for table in ("recommendation_item", "recommendation_pool"):
        present = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        for column in ("director_boost", "llm_rank_score"):
            if column in present:
                conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.execute("UPDATE schema_version SET version = 22")


# Forward migrations, keyed by the schema version they bring the database TO.
# To add a migration, bump SCHEMA_VERSION and add an entry here; init_schema runs every entry
# above the database's current version in order. Each migration must update schema_version itself.
MIGRATIONS: dict[int, Callable[[Any], None]] = {
    7: _migrate_v7, 8: _migrate_v8, 9: _migrate_v9, 10: _migrate_v10, 11: _migrate_v11, 12: _migrate_v12,
    13: _migrate_v13, 14: _migrate_v14, 15: _migrate_v15, 16: _migrate_v16, 17: _migrate_v17,
    18: _migrate_v18, 19: _migrate_v19, 20: _migrate_v20, 21: _migrate_v21, 22: _migrate_v22,
}


def _seed_defaults(conn: Any) -> None:
    """Create the local Watchlist playlist if missing (idempotent)."""
    from .library import WATCHLIST  # library imports db; keep the import local

    conn.execute(
        "INSERT INTO playlist (name, source, remove_when_watched) "
        "SELECT ?, 'local', 1 WHERE NOT EXISTS (SELECT 1 FROM playlist WHERE name = ?)",
        (WATCHLIST, WATCHLIST),
    )


class MigrationError(Exception):
    pass


# Substrings of libsql exception messages (lower-cased), from the Task 1 findings.
_SQL_ERROR_MARKERS = ("constraint failed",)
_NETWORK_ERROR_MARKERS = (
    "sync error", "dispatch error", "tcp connect", "connection refused", "connection reset",
    "timed out", "dns", "jwt", "unauthorized", "status=401", "status=403", "status=5",
)


def init_schema(conn: Any) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT INTO schema_version (version) SELECT ? WHERE NOT EXISTS (SELECT 1 FROM schema_version)",
        (SCHEMA_VERSION,),
    )
    version = conn.execute("SELECT version FROM schema_version").fetchone()[0]
    while version < SCHEMA_VERSION:
        migrate = MIGRATIONS.get(version + 1)
        if migrate is None:
            raise MigrationError(f"no migration defined to reach schema version {version + 1}")
        migrate(conn)
        version = conn.execute("SELECT version FROM schema_version").fetchone()[0]
    _seed_defaults(conn)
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


@dataclass(frozen=True)
class Database:
    """A database target: the Live database or the Sandbox (see GLOSSARY.md)."""

    path: Path
    turso: TursoConfig | None = None
    sandbox: bool = False

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        """A connection that commits when the block ends cleanly, rolls back otherwise, and closes."""
        conn = connect(self.path, self.turso)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def describe(self) -> str:
        if self.sandbox:
            return f"the Sandbox ({self.path})"
        if self.turso is not None:
            return f"the Live database (Turso {self.turso.url})"
        return f"the Live database ({self.path})"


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
