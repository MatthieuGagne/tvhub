# Recommendation pool (#126) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the one-shot 15-card refresh with a persistent availability-verified pool that surfaces 10-card chunks on demand.

**Architecture:** A `recommendation_pool` staging reservoir is refilled (gather → availability-check ≤100 JustWatch lookups → DeepSeek-rank → bank 30), then surfaced 10-at-a-time as pure DB reads when the current chunk drains. Ranking happens at refill; surfacing is zero-network. A shared per-host rate limiter plus `film_offer`/`tmdb_miss` caches bound third-party calls.

**Tech Stack:** Python 3.13, FastAPI, libsql/SQLite, httpx, pytest; Svelte 5 + TypeScript frontend.

**Spec:** `docs/superpowers/specs/2026-12-21-recommendation-pool-design.md`

## Global Constraints

- Python ≥3.13; deps unchanged (no new libraries — limiter/caches are stdlib + SQLite).
- Schema version must go 6 → 7 with a `migrate_v7` entry **and** the same tables in `SCHEMA` (fresh-DB path), per `db.py`'s existing pattern.
- Slot sizes become **3 / 5 / 2**; `shown` TTL becomes **14 days** (`shown_ttl_days`); `not_seen` keeps `cooldown_days` (30).
- Chunk size and pool floor are both **10**; pool target **30**; refill availability budget **100**; pool rows older than **60 days** are dropped.
- Turso round-trip hygiene: every multi-row write uses chunked `executemany`-style statements (see existing `add_recommendation_items`, `upsert_recommendation_exclusions`).
- Run `pytest tests/<file>` scoped to the task's files; run the full suite once at the end of each task's commit only when a narrower run does not cover the change.
- Commit after each task with `git add <files> && git commit -m "<msg>"`.

---

### Task 1: Schema v7 — pool, film_offer, tmdb_miss tables + migration

**Files:**
- Modify: `src/tvhub/db.py` (SCHEMA block, `SCHEMA_VERSION`, `MIGRATIONS`)
- Test: `tests/test_migration.py`

**Interfaces:**
- Produces: tables `recommendation_pool`, `film_offer`, `tmdb_miss`; `SCHEMA_VERSION = 7`; `MIGRATIONS[7]`.
- Consumes: nothing (foundation).

- [ ] **Step 1: Add the three tables to `SCHEMA`** (in `db.py`, inside the existing `SCHEMA = """…"""` block, after the `tmdb_meta` table and before `schema_version`):

```sql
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
    fetched_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tmdb_miss (
    key             TEXT PRIMARY KEY,
    fetched_at      TEXT NOT NULL
);
```

- [ ] **Step 2: Bump the version and add the migration.** Change `SCHEMA_VERSION = 6` to `7`, and add a migration that mirrors the three `CREATE TABLE` statements (fresh DBs get them via `SCHEMA`; existing v6 DBs via `migrate_v7`):

```python
SCHEMA_VERSION = 7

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
        """
    )

MIGRATIONS: dict[int, Callable[[Any], None]] = {7: _migrate_v7}
```

- [ ] **Step 3: Write failing tests** in `tests/test_migration.py` (append; follow the existing helper style in that file). Two tests: (a) an existing v6 DB (build one by running `init_schema` at v6 semantics — or open a fixture with `schema_version` set to 6) migrates to v7 and the three tables exist; (b) a fresh DB has `schema_version = 7` and the three tables.

```python
def test_migrate_v6_to_v7_adds_pool_tables(tmp_path):
    path = tmp_path / "v6.db"
    # create a v6 database by hand: run SCHEMA minus the new tables, set version 6
    ...
    # then connect() and assert schema_version == 7 and tables exist
    conn = db.connect(path)
    with conn:
        version = conn.execute("SELECT version FROM schema_version").fetchone()["version"]
        tables = {r["name"] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    assert version == 7
    assert {"recommendation_pool", "film_offer", "tmdb_miss"} <= tables


def test_migrate_v6_cleans_up_one_shot_recommendations(tmp_path):
    path = tmp_path / "v6.db"
    # Build a v6 database with old one-shot recommendation data: run SCHEMA, set
    # version 6, insert a film + batch + item + shown/seen exclusions.
    raw = sqlite3.connect(path)
    raw.execute("PRAGMA foreign_keys = ON")
    raw.executescript(db.SCHEMA)
    raw.execute("DELETE FROM schema_version; INSERT INTO schema_version VALUES (6)")
    raw.execute("INSERT INTO film (title, fetched_at) VALUES ('old', '1970-01-01T00:00:00+00:00')")
    raw.execute("INSERT INTO recommendation_batch (created_at, status) VALUES ('2026-01-01', 'ok')")
    raw.execute(
        "INSERT INTO recommendation_item (batch_id, position, film_id, title, score, reason, source) "
        "VALUES (1, 0, 1, 'old', 50.0, 'r', 'tmdb')"
    )
    raw.execute("INSERT INTO recommendation_exclusion (film_id, kind, created_at) VALUES (1, 'shown', '2026-01-01')")
    raw.execute("INSERT INTO recommendation_exclusion (film_id, kind, created_at) VALUES (1, 'seen', '2026-01-01')")
    raw.commit()
    raw.close()
    conn = db.connect(path)
    assert conn.execute("SELECT COUNT(*) FROM recommendation_batch").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM recommendation_item").fetchone()[0] == 0
    kinds = {r[0] for r in conn.execute("SELECT kind FROM recommendation_exclusion")}
    assert kinds == {"seen"}   # 'shown' dropped, permanent 'seen' preserved
```

(`test_migration.py` will need `import sqlite3` at the top for the raw v6 setup.)

Use the actual `db.init_schema` by first creating a DB at version 6: open a raw `sqlite3.connect(path)`, run `db.SCHEMA`, then `DELETE FROM schema_version; INSERT INTO schema_version VALUES (6);`, close, then `db.connect(path)` and assert v7. (Read `tests/test_migration.py` to match its existing construction pattern exactly.)

- [ ] **Step 4: Run the tests.** `pytest tests/test_migration.py -v` → PASS.

- [ ] **Step 5: Commit.** `git add src/tvhub/db.py tests/test_migration.py && git commit -m "feat(db): schema v7 — recommendation pool, film_offer, tmdb_miss"`.

---

### Task 2: Config — slots 3/5/2, shown TTL 14, pool/rate keys

**Files:**
- Modify: `src/tvhub/config.py` (`RecommendConfig`, `Config`)
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `RecommendConfig.slot_new=3, slot_gem=5, slot_classic=2, shown_ttl_days=14, pool_target=30, pool_floor=10, chunk_size=10, refill_budget=100, pool_max_age_days=60` (keeps `cooldown_days=30` for `not_seen`); `Config.justwatch_rate_rps=2.0, tmdb_rate_rps=2.0, toutv_rate_rps=2.0`.
- Consumes: Task 1 (nothing config-dependent there).

- [ ] **Step 1: Edit `RecommendConfig`** — change the three slot defaults and append the pool keys:

```python
@dataclass(frozen=True)
class RecommendConfig:
    model: str = "deepseek-chat"
    slot_new: int = 3
    slot_gem: int = 5
    slot_classic: int = 2
    fame_votes: int = 5000
    new_window_years: int = 2
    new_min_votes: int = 50
    gem_min_votes: int = 150
    favourite_directors: tuple[str, ...] = DEFAULT_FAVOURITE_DIRECTORS
    cooldown_days: int = 30          # "Maybe later" (not_seen) cooldown
    shown_ttl_days: int = 14         # shown exclusion TTL (was cooldown_days for shown)
    pool_target: int = 30
    pool_floor: int = 10
    chunk_size: int = 10
    refill_budget: int = 100
    pool_max_age_days: int = 60
```

- [ ] **Step 2: Add rate-limit fields to `Config`:**

```python
    api_token: str | None = field(default=None, repr=False)
    justwatch_rate_rps: float = 2.0
    tmdb_rate_rps: float = 2.0
    toutv_rate_rps: float = 2.0
```

- [ ] **Step 3: Write/update tests** in `tests/test_config.py` asserting the new defaults (`RecommendConfig().slot_new == 3`, `.shown_ttl_days == 14`, `.pool_target == 30`, `Config().justwatch_rate_rps == 2.0`). Also add a `load_config` test if `test_config.py` exercises TOML: a config file with `[recommend]` overrides (e.g. `slot_new = 4`, `shown_ttl_days = 21`) round-trips.

- [ ] **Step 4: Run.** `pytest tests/test_config.py -v` → PASS.

- [ ] **Step 5: Commit.** `git add src/tvhub/config.py tests/test_config.py && git commit -m "feat(config): slot 3/5/2, 14-day shown TTL, pool and rate keys"`.

---

### Task 3: Shared rate limiter

**Files:**
- Create: `src/tvhub/ratelimit.py`
- Modify: `src/tvhub/justwatch.py` (`JustWatch.__init__`, `_query`), `src/tvhub/tmdb.py` (`Tmdb.__init__`, `_get`), `src/tvhub/toutv.py` (`TouTv.__init__` and its request method), `src/tvhub/cli/common.py` (`make_justwatch`, `make_tmdb`, `make_toutv`)
- Test: `tests/test_ratelimit.py` (new)

**Interfaces:**
- Produces: `RateLimiter(rps: float)` with `acquire() -> None`; clients accept `rate: float = 0.0` and call `self._limiter.acquire()` at the top of their request method.
- Consumes: Task 2 (rate config values flow through `make_*`).

- [ ] **Step 1: Write the failing test** `tests/test_ratelimit.py`:

```python
import time
from tvhub.ratelimit import RateLimiter


def test_limiter_enforces_min_interval():
    limiter = RateLimiter(rps=5.0)   # 0.2 s interval
    start = time.monotonic()
    for _ in range(3):
        limiter.acquire()
    elapsed = time.monotonic() - start
    assert elapsed >= 0.4  # 3 calls -> 2 gaps of >= 0.2 s


def test_zero_rps_is_unbounded():
    limiter = RateLimiter(0.0)
    start = time.monotonic()
    for _ in range(100):
        limiter.acquire()
    assert time.monotonic() - start < 0.5
```

- [ ] **Step 2: Run to confirm failure.** `pytest tests/test_ratelimit.py -v` → FAIL (`ModuleNotFoundError: tvhub.ratelimit`).

- [ ] **Step 3: Implement `src/tvhub/ratelimit.py`:**

```python
"""Min-interval rate limiter for third-party HTTP clients."""

import threading
import time


class RateLimiter:
    def __init__(self, rps: float) -> None:
        self._interval = 1.0 / rps if rps > 0 else 0.0
        self._lock = threading.Lock()
        self._next = 0.0

    def acquire(self) -> None:
        if self._interval <= 0:
            return
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                time.sleep(self._next - now)
            self._next = max(self._next, now) + self._interval
```

- [ ] **Step 4: Wire into `JustWatch`.** Import `RateLimiter`; add `rate: float = 0.0` to `__init__`; store `self._limiter = RateLimiter(rate)`; call `self._limiter.acquire()` as the first line of `_query`.

```python
from .ratelimit import RateLimiter
...
    def __init__(self, country: str = "CA", language: str = "en",
                 transport: httpx.BaseTransport | None = None, rate: float = 0.0) -> None:
        ...
        self._limiter = RateLimiter(rate)

    def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self._limiter.acquire()
        try:
            resp = self._client.post(JW_URL, json={"query": query, "variables": variables})
        ...
```

- [ ] **Step 5: Wire into `Tmdb`.** Same pattern: `rate: float = 0.0` on `__init__`, `self._limiter = RateLimiter(rate)`, `self._limiter.acquire()` at the top of `_get`. Mirror `Tmdb.__init__`'s existing signature exactly (it already has `transport`).

- [ ] **Step 6: Wire into `TouTv`.** Same pattern on `TouTv.__init__` and its request method (read `src/tvhub/toutv.py` for the exact request method name — likely `_get`/`fetch_titles`'s HTTP call; add `acquire()` at the single HTTP entry point).

- [ ] **Step 7: Pass rate from config in `src/tvhub/cli/common.py`:**

```python
def make_justwatch(config: Config) -> JustWatch:
    return JustWatch(country=config.country, rate=config.justwatch_rate_rps)

def make_toutv(config: Config) -> TouTv:
    return TouTv(rate=config.toutv_rate_rps)

def make_tmdb(config: Config) -> Tmdb:
    return Tmdb(config.tmdb_api_key, rate=config.tmdb_rate_rps)
```

(Check `TouTv.__init__` and `Tmdb.__init__` current signatures before editing; `make_toutv` currently takes no `config` arg — add it, and update its only caller in `make_hub`.)

- [ ] **Step 8: Run.** `pytest tests/test_ratelimit.py tests/test_justwatch.py tests/test_tmdb.py -v` → PASS (existing client tests must still pass with the new default `rate=0.0`).

- [ ] **Step 9: Commit.** `git add src/tvhub/ratelimit.py src/tvhub/justwatch.py src/tvhub/tmdb.py src/tvhub/toutv.py src/tvhub/cli/common.py tests/test_ratelimit.py && git commit -m "feat(ratelimit): shared per-host rate limiter for JW/TMDB/TOU.TV"`.

---

### Task 4: Pool + cache library functions

**Files:**
- Modify: `src/tvhub/library.py`
- Test: `tests/test_library.py`

**Interfaces:**
- Produces (all in `library.py`):
  - `PoolRow` `NamedTuple` with fields `film_id, tmdb_id, title, year, slot, source, taste_score, director_boost, genre_penalty, code_score, llm_rank_score, reason, available, gathered_at`.
  - `bank_pool_films(conn, rows: Sequence[PoolRow]) -> None`
  - `pool_films(conn, before: str) -> list[sqlite3.Row]` (rows gathered after `before`, ordered `code_score DESC, tmdb_id`)
  - `pool_count(conn) -> int`
  - `delete_pool_films(conn, film_ids: Iterable[int]) -> None`
  - `drop_stale_pool(conn, before: str) -> int`
  - `pool_film_ids(conn) -> set[int]`
  - `put_film_offer(conn, justwatch_id, offers_json: str, now: str) -> None`
  - `get_film_offer(conn, justwatch_id, fresh_after: str) -> str | None`
  - `put_tmdb_miss(conn, key: str, now: str) -> None`
  - `get_tmdb_miss(conn, key: str, fresh_after: str) -> bool`
- Consumes: Task 1 (tables exist).

- [ ] **Step 1: Write failing tests** in `tests/test_library.py` (append). Cover: bank→pool_films round-trip preserving all fields; `pool_count`; `delete_pool_films`; `drop_stale_pool` removes old rows only; `bank_pool_films` upserts (re-bank same `film_id` replaces the row); `film_offer` round-trip with a `fresh_after` cutoff (stale row returns `None`); `tmdb_miss` round-trip (present/absent within TTL). Use a real in-memory/`tmp_path` DB via the existing fixture in `test_library.py` (read its `conftest`/fixture first).

- [ ] **Step 2: Run to confirm failure.** `pytest tests/test_library.py -v` → FAIL on the new names.

- [ ] **Step 3: Implement** in `library.py` (near the recommendation persistence section, after `maybe_later_items`):

```python
class PoolRow(NamedTuple):
    film_id: int
    tmdb_id: int | None
    title: str
    year: int | None
    slot: str
    source: str
    taste_score: float | None
    director_boost: float | None
    genre_penalty: float | None
    code_score: float
    llm_rank_score: float | None
    reason: str | None
    available: str | None
    gathered_at: str


_POOL_CHUNK_ROWS = 100

_UPSERT_POOL = """INSERT INTO recommendation_pool
    (film_id, tmdb_id, title, year, slot, source, taste_score, director_boost,
     genre_penalty, code_score, llm_rank_score, reason, available, gathered_at)
    VALUES {rows}
    ON CONFLICT(film_id) DO UPDATE SET
      tmdb_id=excluded.tmdb_id, title=excluded.title, year=excluded.year,
      slot=excluded.slot, source=excluded.source, taste_score=excluded.taste_score,
      director_boost=excluded.director_boost, genre_penalty=excluded.genre_penalty,
      code_score=excluded.code_score, llm_rank_score=excluded.llm_rank_score,
      reason=excluded.reason, available=excluded.available, gathered_at=excluded.gathered_at"""


def bank_pool_films(conn: sqlite3.Connection, rows: Sequence[PoolRow]) -> None:
    for start in range(0, len(rows), _POOL_CHUNK_ROWS):
        chunk = rows[start : start + _POOL_CHUNK_ROWS]
        placeholders = ", ".join(["(" + ", ".join(["?"] * 14) + ")"] * len(chunk))
        conn.execute(
            _UPSERT_POOL.format(rows=placeholders),
            [value for row in chunk for value in row],
        )


def pool_films(conn: sqlite3.Connection, before: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM recommendation_pool WHERE gathered_at > ? ORDER BY code_score DESC, tmdb_id",
        (before,),
    ).fetchall()


def pool_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM recommendation_pool").fetchone()["n"]


def delete_pool_films(conn: sqlite3.Connection, film_ids: Iterable[int]) -> None:
    ids = list(dict.fromkeys(film_ids))
    for start in range(0, len(ids), _POOL_CHUNK_ROWS):
        chunk = ids[start : start + _POOL_CHUNK_ROWS]
        conn.execute(
            f"DELETE FROM recommendation_pool WHERE film_id IN ({','.join('?' * len(chunk))})",
            chunk,
        )


def drop_stale_pool(conn: sqlite3.Connection, before: str) -> int:
    return conn.execute(
        "DELETE FROM recommendation_pool WHERE gathered_at < ?", (before,)
    ).rowcount


def pool_film_ids(conn: sqlite3.Connection) -> set[int]:
    return {r["film_id"] for r in conn.execute("SELECT film_id FROM recommendation_pool")}


def put_film_offer(conn: sqlite3.Connection, justwatch_id: str, offers: str, now: str) -> None:
    conn.execute(
        "INSERT INTO film_offer (justwatch_id, offers, fetched_at) VALUES (?, ?, ?) "
        "ON CONFLICT(justwatch_id) DO UPDATE SET offers=excluded.offers, fetched_at=excluded.fetched_at",
        (justwatch_id, offers, now),
    )


def get_film_offer(conn: sqlite3.Connection, justwatch_id: str, fresh_after: str) -> str | None:
    row = conn.execute(
        "SELECT offers FROM film_offer WHERE justwatch_id = ? AND fetched_at > ?",
        (justwatch_id, fresh_after),
    ).fetchone()
    return row["offers"] if row else None


def put_tmdb_miss(conn: sqlite3.Connection, key: str, now: str) -> None:
    conn.execute(
        "INSERT INTO tmdb_miss (key, fetched_at) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET fetched_at=excluded.fetched_at",
        (key, now),
    )


def get_tmdb_miss(conn: sqlite3.Connection, key: str, fresh_after: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM tmdb_miss WHERE key = ? AND fetched_at > ?", (key, fresh_after)
    ).fetchone()
    return row is not None
```

- [ ] **Step 4: Run.** `pytest tests/test_library.py -v` → PASS.

- [ ] **Step 5: Commit.** `git add src/tvhub/library.py tests/test_library.py && git commit -m "feat(library): pool, film_offer and tmdb_miss storage"`.

---

### Task 5: Feedback-reason race fix (R8)

**Files:**
- Modify: `src/tvhub/library.py` (`set_recommendation_feedback`, `set_feedback_reason`), `src/tvhub/recommend.py` (`set_reason`)
- Test: `tests/test_library.py`, `tests/test_recommend_api.py`

**Interfaces:**
- Consumes: nothing new.
- Produces: `set_recommendation_feedback` preserves `feedback_reason` on an identical-status re-post; `set_feedback_reason` returns a row count and only writes when the item is still `dismissed`; `RecommendationEngine.set_reason` uses the guarded write and raises `Conflict` on a stale (non-dismissed) item.

- [ ] **Step 1: Write the failing regression test** in `tests/test_library.py` (append), replaying the item-544 timeline — dismiss → reason → duplicate dismiss → reason must survive:

```python
def test_duplicate_dismissal_preserves_reason(conn, now):  # match the file's fixture names
    film_id = library.find_or_create_film(conn, title="X", year=2001, tmdb_id=1)
    batch_id = library.create_recommendation_batch(conn, now, "test")
    item_id = library.add_recommendation_items(conn, batch_id, [
        library.ItemRow(0, film_id, "X", 2001, None, None, "tmdb", 50.0, None, None,
                        "reason", "gem", 50.0, 0.0, 50.0, 7.0, 1000, None)
    ])  # add_recommendation_items returns None — capture via SELECT instead (see below)
    ...
    library.set_recommendation_feedback(conn, item_id, "dismissed", now)
    library.set_feedback_reason(conn, item_id, "genre")
    # duplicate/late dismissal arrives
    library.set_recommendation_feedback(conn, item_id, "dismissed", now)
    item = library.get_recommendation_item(conn, item_id)
    assert item["feedback_reason"] == "genre"
```

Read `tests/test_library.py`'s existing `test_new_feedback_clears_the_reason` (line ~428) for the exact fixture/db setup and how it obtains an `item_id` — reuse that setup; note `add_recommendation_items` inserts rows and the item id is read back via `recommendation_items(conn, batch_id)`.

- [ ] **Step 2: Run to confirm failure.** `pytest tests/test_library.py::test_duplicate_dismissal_preserves_reason -v` → FAIL (reason is NULL after the duplicate dismissal).

- [ ] **Step 3: Fix `set_recommendation_feedback`** in `library.py`:

```python
def set_recommendation_feedback(
    conn: sqlite3.Connection, item_id: int, status: str, now: str
) -> None:
    """Record feedback; a *changed* answer clears an earlier reason, a re-post of the
    same status keeps it (fixes the concurrent-refresh reason race, #126 R8)."""
    conn.execute(
        "UPDATE recommendation_item SET feedback = ?, feedback_at = ?, "
        "feedback_reason = CASE WHEN feedback = ? THEN feedback_reason ELSE NULL END "
        "WHERE id = ?",
        (status, now, status, item_id),
    )
```

- [ ] **Step 4: Fix `set_feedback_reason`** in `library.py` to be a guarded write returning row count:

```python
def set_feedback_reason(conn: sqlite3.Connection, item_id: int, reason: str) -> int:
    cur = conn.execute(
        "UPDATE recommendation_item SET feedback_reason = ? "
        "WHERE id = ? AND feedback = 'dismissed'",
        (reason, item_id),
    )
    return cur.rowcount
```

- [ ] **Step 5: Update `RecommendationEngine.set_reason`** in `recommend.py` to use the guarded write (drop the read-then-write `get_recommendation_item` check before the reason write):

```python
            else:
                if library.set_feedback_reason(conn, item_id, reason) == 0:
                    raise Conflict("a reason only follows Not interested")
```

(The existing `item["feedback"] != "dismissed"` early check stays for the `mood` branch and the `NotFound` case; the guarded write closes the concurrent window.)

- [ ] **Step 6: Run.** `pytest tests/test_library.py tests/test_recommend_api.py -v` → PASS (existing `test_reason_is_stored_and_can_be_replaced`, `test_reason_errors`, `test_new_feedback_clears_the_reason` must still pass — note `test_new_feedback_clears_the_reason` asserts the *change* case still clears, which the `CASE` preserves).

- [ ] **Step 7: Commit.** `git add src/tvhub/library.py src/tvhub/recommend.py tests/test_library.py && git commit -m "fix(recommend): preserve reason on identical re-dismissal (R8 race)"`.

---

### Task 6: Refill — widened gather, budgeted availability, bank + rank

**Files:**
- Modify: `src/tvhub/pools.py` (`gather` — widen + `new`-slot proposals), `src/tvhub/recommend.py` (new `_refill`, `_widen_proposals`)
- Test: `tests/test_recommend.py`, `tests/test_pools.py`

**Interfaces:**
- Consumes: Task 4 (`library.bank_pool_films`, `pool_film_ids`, `pool_films`, `drop_stale_pool`, `get/put_film_offer`, `get/put_tmdb_miss`), Task 2 config.
- Produces: `RecommendationEngine._refill() -> None` banks ~`pool_target` films with `code_score`, `reason`, `llm_rank_score`, `available` set. Uses `refill_budget` JustWatch lookups (30/50/20 per seat).

- [ ] **Step 1: Widen `pools.gather`** to return more candidates per seed (more recommendation pages) — read `pools.py` `gather`'s `tmdb.recommendations(seed)` calls and add a `page` loop (TMDB recommendations default to page 1; call pages 1..2). Keep the existing return signature `(meta, drops, love_origin)`. Add a test in `tests/test_pools.py` asserting page 2 is requested.

- [ ] **Step 2: Extend proposals to the `new` slot** — in `recommend.py`, `_propose` currently says "Gem (lesser-known) and Classic (famous older) slots only. Exclude recent releases." Change to also propose recent films for `new`; parse/resolve them as today, but classify without the `new`-exclusion:

```python
        user = (
            f"Taste profile:\n{profile}\n\n"
            "Propose about 40 feature films across the New (recent), Gem (lesser-known) "
            "and Classic (famous older) slots. Include bold, surprising deep cuts.\n"
            "Reply as {\"proposals\":[{\"title\":str,\"year\":int,\"reason\":str}]}."
        )
```

- [ ] **Step 3: Write the failing test** for `_refill` in `tests/test_recommend.py` (follow the existing `test_refresh_fills_slots_and_saves_score_parts` fixture/stub setup — read it first). Assert: after `engine._refill()`, `library.pool_count(conn) > 0`, every pool row's `available` names only subscribed services, and the number of JustWatch `search` calls made is ≤ `config.refill_budget`. Use a `SearchJustWatch` stub (as in `tests/test_recommend_api.py`) that counts calls.

- [ ] **Step 4: Run to confirm failure.** `pytest tests/test_recommend.py::test_refill_banks_available_candidates -v` → FAIL (`_refill` missing).

- [ ] **Step 5: Implement `_refill`** in `recommend.py`. It mirrors `_run`'s candidate pipeline but banks to the pool and ranks in place. Key deltas from `_run`:

```python
    def _refill(self) -> None:
        subscribed = self._subscribed_ids()
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        with self._db() as conn:
            seeds = library.seed_films(conn, SEED_LIMIT)
            want_rows = library.want_films(conn)
            existing_pool = library.pool_film_ids(conn)
        wants = {row["tmdb_id"]: row for row in want_rows}
        diary_films = self._diary_films(want_rows)
        weights = build_weights(diary_films)
        seeds_by_love = love_seeds(
            [f for f in diary_films if not f.want], self.config.favourite_directors
        )
        penalties = self._genre_penalties()
        today = datetime.fromisoformat(self.now()).date()
        gathered = gather(self.tmdb, seeds, weights, self.config, today, excluded_tmdb, list(seeds_by_love))
        if gathered is None:
            raise ValueError("TMDB unavailable: cannot refill the pool")
        movies, _drops, _love = gathered
        # ... build candidates exactly as _run does (gathered + wants + proposals) ...

        # Budgeted availability: RESERVE_FACTOR is replaced by a per-seat budget that
        # sums to refill_budget (3/5/2 * 10 = 30/50/20 = 100).
        sizes = slot_sizes(self.config)
        budget = {
            slot: (self.config.refill_budget * sizes[slot]) // self.config.chunk_size
            for slot in SLOTS
        }
        banked: list[library.PoolRow] = []
        used: set[int] = set()
        for slot in SLOTS:
            in_slot = sorted(
                (c for c in candidates.values() if c.slot == slot),
                key=lambda c: (-c.code_score, c.tmdb_id),
            )
            checked = 0
            for c in in_slot:
                if checked >= budget[slot]:
                    break
                checked += 1
                if c.tmdb_id in used:
                    continue
                resolved = resolve_pick(self.justwatch, c.title, c.year)
                if resolved is None or resolved.tmdb_id in excluded_tmdb or plain(resolved.title) in excluded_titles:
                    continue
                avail = tuple(sid for sid in resolved.available if sid in subscribed)
                if not avail:
                    continue
                used.add(c.tmdb_id)
                banked.append(self._pool_row(c, resolved, avail, existing_pool))
            if len(banked) >= self.config.pool_target:
                break

        # DeepSeek-rank the banked candidates per slot; store reason + llm_rank on the rows.
        ranked_rows = self._rank_pool(banked)
        with self._db() as conn:
            library.bank_pool_films(conn, ranked_rows)
            cutoff = self._future(-self.config.pool_max_age_days)
            library.drop_stale_pool(conn, cutoff)
```

Add two helpers:

```python
    def _pool_row(self, candidate: Candidate, resolved: ResolvedFilm,
                  avail: tuple[str, ...], existing_pool: set[int]) -> library.PoolRow:
        film_id = ...  # find_or_create_film(resolved...) committed per film, like _persist
        return library.PoolRow(
            film_id=film_id, tmdb_id=candidate.tmdb_id, title=resolved.title,
            year=resolved.year, slot=candidate.slot, source=candidate.source,
            taste_score=candidate.taste, director_boost=candidate.boost,
            genre_penalty=candidate.penalty, code_score=candidate.code_score,
            llm_rank_score=None, reason=None,
            available=", ".join(rule_for(sid).name for sid in avail) or None,
            gathered_at=self.now(),
        )
```

Film creation must happen on a real connection (like `_persist`'s per-pick `find_or_create_film` + `conn.commit()`). Do the `find_or_create_film`/`set_justwatch_match`/`set_film_poster` work inside `_pool_row` using a fresh `self._db()` transaction per film, and cache `film_id` keyed by `tmdb_id`.

`_rank_pool(rows)` builds per-slot `RankLine`s from the banked rows, calls `self._rank(profile, rank_lines)` (reuse `_build_profile`/`_rank`), and returns the rows with `llm_rank_score=rank_score(rank, n)` and `reason=<llm or _code_reason>` set — mirroring `_run`'s degraded/ranked branch. On `DeepSeekError`, leave `llm_rank_score=None` and set `reason=_code_reason(meta)`.

- [ ] **Step 6: Wire the `film_offer` cache into refill availability.** In `_refill`'s availability loop, after `resolve_pick` returns a hit with a `justwatch_id`, store the offers: `library.put_film_offer(conn, resolved.justwatch_id, json.dumps(offers), now)`. And before calling `resolve_pick`, short-circuit if the film already has a cached `justwatch_id` + `film_offer` (skip the `search` call, reuse cached offers → reconstruct `available` via `offered_services`). This is what makes a 30-film cycle cost ≤100 lookups and refills across runs cheap.

- [ ] **Step 7: Run.** `pytest tests/test_recommend.py tests/test_pools.py -v` → PASS.

- [ ] **Step 8: Commit.** `git add src/tvhub/pools.py src/tvhub/recommend.py tests/test_recommend.py tests/test_pools.py && git commit -m "feat(recommend): refill pools with budgeted availability and refill-time ranking"`.

---

### Task 7: Surface on drain + queue_size + manual refresh

**Files:**
- Modify: `src/tvhub/recommend.py` (`latest`, `_surface`, `start_refresh`/`refresh` for manual), `src/tvhub/core.py` (`recommendations` passthrough unchanged)
- Test: `tests/test_recommend.py`, `tests/test_recommend_api.py`

**Interfaces:**
- Consumes: Task 6 (`_refill`), Task 4 (`pool_films`, `delete_pool_films`, `pool_count`).
- Produces: `latest()` returns `queue_size` and auto-surfaces on drain; `_surface()` pops a 10-card chunk; manual `refresh()` returns undrained cards to the pool.

- [ ] **Step 1: Write the failing tests** in `tests/test_recommend.py`:

  - `test_drained_chunk_auto_surfaces_next_chunk`: seed the pool with ≥10 rows (via `_refill` or direct `bank_pool_films`), surface a chunk, mark all 10 items `dismissed`, call `latest()` and assert a new chunk of 10 items appears and `queue_size` drops.
  - `test_chunk_never_surfaces_below_ten`: pool with 9 rows → `latest()` returns `running` (refill triggered) and no partial chunk.
  - `test_manual_refresh_returns_undrained_to_pool`: surface 10, leave 3 without feedback, call `refresh()`, assert those 3 film ids are back in the pool (or their `shown` exclusion cleared) and a fresh chunk is surfaced.
  - `test_queue_size_in_latest`: bank N rows → `latest()["queue_size"] == N`.

Use the existing stub fixtures (`SearchJustWatch`, `FakeLLM`) and `make_client`/`engine` setup from `tests/test_recommend.py`/`test_recommend_api.py`.

- [ ] **Step 2: Run to confirm failure.** `pytest tests/test_recommend.py -k "surface or queue_size or undrained" -v` → FAIL.

- [ ] **Step 3: Implement `_surface`** in `recommend.py`:

```python
    def _surface(self) -> int | None:
        """Pop and persist a 10-card chunk from the pool, or None when fewer than 10
        eligible films remain. Zero JustWatch/DeepSeek calls."""
        subscribed = self._subscribed_ids()
        excluded_tmdb, excluded_titles = self._collect_exclusions()
        now = self.now()
        with self._db() as conn:
            rows = library.pool_films(conn, now)
        eligible = [
            r for r in rows
            if (r["tmdb_id"] not in excluded_tmdb) and (plain(r["title"]) not in excluded_titles)
        ]
        if len(eligible) < self.config.pool_floor:
            return None
        # slot quotas with spillover (reuse slots.fill on lightweight candidates)
        ...
        if len(chosen) < self.config.chunk_size:
            return None
        batch_id = library.create_recommendation_batch(conn, now, self.config.model)
        # build ItemRow list from chosen pool rows (source, score=0.5*code+0.5*llm_rank,
        # reason, slot, taste/director/genre/rank, vote fields from cached tmdb_meta)
        # write items + shown exclusions (14-day) + delete popped rows in one transaction
        return batch_id
```

Reuse the `ItemRow` construction from `_persist` (the film already exists in the pool with a `film_id`; skip `find_or_create_film`). `score = candidate-style 0.5*code_score + 0.5*llm_rank_score` (or `code_score` when `llm_rank_score` is `None`). Fetch `vote_average`/`vote_count` for display via a cached `_fill_meta` of the chosen `tmdb_id`s (metadata was already fetched during refill, so this is a cache hit). Persist in one short transaction: `add_recommendation_items`, `upsert_recommendation_exclusions(..., "shown", now, self._future(self.config.shown_ttl_days))`, `finish_recommendation_batch(..., "ok", ...)`, `delete_pool_films(conn, popped_film_ids)`.

- [ ] **Step 4: Implement auto-surface + `queue_size` in `latest()`.** After computing `items`/`status`, if there is no `running` batch, add:

```python
        if running is None and ok is not None and not items and attempt is not None and attempt["status"] == "ok":
            # current chunk drained -> surface the next one, else start a refill
            surfaced = self._surface()
            if surfaced is None:
                self._start_refill_in_background()
                return { ... "status": "running", "queue_size": self._queue_size(), ... }
            return self.latest()   # re-read to return the fresh chunk
        ...
        result = { ..., "queue_size": self._queue_size() }
```

Add `_queue_size()` = `library.pool_count(conn)` and a `_start_refill_in_background()` that runs `_refill()` (in-process: the frontend already polls, so running it synchronously on the GET request is acceptable for a first cut; wrap in try/except and finish any `running` batch as `failed` on error, mirroring `run_refresh`). If you instead reuse the existing `BackgroundTasks` flow, keep it consistent with `POST /refresh`.

- [ ] **Step 5: Manual refresh semantics (`refresh`/`start_refresh`).** Change `refresh()` so a manual refresh refills then surfaces immediately, and returns undrained cards to the pool first:

```python
    def refresh(self) -> dict:
        batch_id = self.start_refresh()
        self._return_undrained_to_pool()
        self._refill()
        surfaced = self._surface()
        if surfaced is None:
            library.finish_recommendation_batch(conn, batch_id, "failed", "refill produced too few films")
        return self.latest()
```

`_return_undrained_to_pool()`: for the latest `ok` batch's items that still have `feedback IS NULL`, re-bank them to the pool (construct `PoolRow` from the `recommendation_item` columns) and clear their `shown` exclusion. Keep `POST /api/recommendations/refresh`'s `start_refresh` + background `run_refresh` working by routing `run_refresh` through the new `_refill`+`_surface` path (update `run_refresh` to call `_refill()` then `_surface()` instead of `_run()`+`_persist()`).

- [ ] **Step 6: Run.** `pytest tests/test_recommend.py tests/test_recommend_api.py -v` → PASS (update any existing refresh tests that assert the old 15-item/4-8-3 behavior or `cooldown_days` shown TTL — the slot-size and TTL changes are expected; adjust assertions to 10 items / 3-5-2 / 14-day).

- [ ] **Step 7: Commit.** `git add src/tvhub/recommend.py src/tvhub/core.py tests/test_recommend.py tests/test_recommend_api.py && git commit -m "feat(recommend): surface 10-card chunks on drain, queue_size, manual-refresh return-to-pool"`.

---

### Task 8: Frontend — queue count + type

**Files:**
- Modify: `frontend/src/lib/api.ts` (add `queue_size` to `Recommendations`), `frontend/src/lib/Recommended.svelte` (header line)
- Test: `frontend/src/lib/api.test.ts` (only if a recommendation shape test exists; otherwise none)

**Interfaces:**
- Consumes: Task 7 (`queue_size` in the JSON).

- [ ] **Step 1: Add the type** in `api.ts`:

```ts
export type Recommendations = {
  status: 'running' | 'ok' | 'failed' | null;
  error: string | null;
  last_error: string | null;
  batch: RecommendationBatch | null;
  items: RecommendationItem[];
  maybe_later: RecommendationItem[];
  queue_size: number;
};
```

- [ ] **Step 2: Show the count** in `Recommended.svelte`, in the header `.card` beside the "Generated …" line (only when `queue_size > 0`):

```svelte
{#if data?.batch}
  <div>Generated {new Date(data.batch.created_at).toLocaleString()}</div>
{/if}
{#if data?.queue_size}
  <div class="muted">{data.queue_size} films in your queue</div>
{/if}
```

- [ ] **Step 3: Build/typecheck the frontend** per the project's command (read `frontend/package.json` scripts — `npm run check` / `svelte-check` / `tsc`). Run it.

- [ ] **Step 4: Commit.** `git add frontend/src/lib/api.ts frontend/src/lib/Recommended.svelte && git commit -m "feat(ui): show films-in-queue count in Recommended header"`.

---

### Task 9: film_offer cache in film detail

**Files:**
- Modify: `src/tvhub/core.py` (`Hub.film`), `src/tvhub/library.py` (already added in Task 4)
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: Task 4 (`get/put_film_offer`).
- Produces: `Hub.film` consults the 7-day `film_offer` cache before calling `justwatch.title`, and stores the result after.

- [ ] **Step 1: Write the failing test** in `tests/test_core.py`: a film whose `film_offer` row is fresh should not trigger a second `justwatch.title` call on `film_detail` (use the existing JustWatch stub from `test_core.py` and count calls); a stale/missing row should fetch and cache.

- [ ] **Step 2: Run to confirm failure.** `pytest tests/test_core.py -k film_offer -v` → FAIL.

- [ ] **Step 3: Implement** in `Hub.film` (around `core.py:338`, the `justwatch.title(jw_id)` call): read a fresh `film_offer` for `jw_id`; if present, parse the JSON back to `StreamOffer`s and skip `title()`; otherwise call `title()`, then `library.put_film_offer(...)` with the serialized offers and `now`. Use `FILM_CACHE_TTL`'s 7-day value as the `fresh_after` window (a module constant `FILM_OFFER_TTL = timedelta(days=7)`).

- [ ] **Step 4: Run.** `pytest tests/test_core.py -v` → PASS.

- [ ] **Step 5: Commit.** `git add src/tvhub/core.py tests/test_core.py && git commit -m "feat(core): cache JustWatch offers 7 days in film detail"`.

---

### Final: Full suite + acceptance

- [ ] **Run the full suite once:** `pytest tests -q` → all green.
- [ ] **Run frontend checks** if the project defines them (`npm run check` in `frontend/`).
- [ ] **Manual acceptance** per the spec §11 (drive a real refresh on a local DB via `uv run tvhub …` or the API, confirming: 10-card chunks, auto-surface on drain, queue count, ≤100 JW lookups, reason persistence). The emulator UI check is out of scope for backend-only changes; note the visual surface verified by the frontend build.
- [ ] Update `docs/backlog.md`: delete the #126 row and mark its "Next" heading appropriately (only after the PR merges).

---

## Self-review notes (executor)

- **Type consistency:** `PoolRow` fields (Task 4) must match `bank_pool_films`' 14-placeholder insert and every `_pool_row` construction (Task 6) and `_return_undrained_to_pool` (Task 7). `library.set_feedback_reason` now returns `int` (Task 5) — update the one caller in `recommend.set_reason`.
- **Spec coverage:** R1 (Task 1/4/6), R2 (Task 2/6), R3 (Task 7), R4 (Task 6 rank-at-refill + Task 7 surface), R5 (Task 2 `shown_ttl_days` + Task 7), R6 (Task 7), R7 (Task 7/8), R8 (Task 5), R9 (Task 3/4/9), R10 (Task 6 `drop_stale_pool`).
- **Do not regress:** existing `tests/test_recommend.py` refresh tests assert 15-item/4-8-3 semantics — they must be updated (not pinned) to the new 10/3-5-2 model in Task 7.
