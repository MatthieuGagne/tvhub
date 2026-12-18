# tvhub — Shared database on Turso

Date: 2026-12-17
Status: approved in brainstorming; awaiting written-spec review

## 1. Purpose

Run tvhub on more than one device (the Windows PC and an Android phone under
Termux) against **one shared set of data**: playlists, diary, recommendations,
service links and every other table in `src/tvhub/db.py`.

- Both devices read and write.
- Internet access is assumed. Without it, tvhub reports the database as
  unreachable; there is no offline mode.
- Free tier only.

Out of scope: offline writes and conflict resolution, more than one user,
hosting the tvhub server itself, automatic per-network Roku selection.

## 2. Evidence from the exploration session (2026-12-17)

- tvhub runs on a Pixel 9 (Android 17, Termux, Python 3.13.13): `uv sync`,
  the frontend build, `lbd`, SSDP discovery and Roku control all work.
- `libsql` 0.1.11 builds from source on the phone (about 5 min 40 s) and passes
  a local create/insert/select smoke test. Sync with a remote database has not
  been tested.
- The database is a single SQLite file of about 500 KB with 13 tables.
- Every request opens its own connection through `db.connect()`
  (`core.py:136`, `recommend.py:193`). All SQL lives in `library.py`,
  `core.py` and `recommend.py`, and relies on `sqlite3.Row` (access by column
  name, `dict(row)`), `lastrowid`, `executemany`, `executescript`,
  `PRAGMA foreign_keys` and one `with conn:` transaction.

## 3. Decision

Turso (hosted libSQL, SQLite-compatible) with an **embedded replica** on each
device. Rejected:

- **Postgres (Neon/Supabase):** rewrites all queries (placeholders,
  `lastrowid` → `RETURNING`, types), and every query costs a network round trip.
- **Cloudflare D1:** HTTP API per query, no client-side transactions, same
  rewrite cost.

## 4. Architecture and data flow

```mermaid
flowchart LR
  A[tvhub PC] --> RA[(replica data/tvhub.db)]
  B[tvhub phone] --> RB[(replica data/tvhub.db)]
  RA -- writes + sync --> T[(Turso primary)]
  RB -- writes + sync --> T
```

- The Turso database is the single source of truth.
- Each device keeps a local replica file at `db_path`.
- **Reads** are served from the local replica.
- **Writes** go to the Turso primary. The writing connection sees its own
  writes immediately.
- **Freshness:** `db.connect()` calls `sync()` every time it opens a
  connection, which is once per request. A change made on one device is visible
  on the other at its next request. Expected cost: about 100 ms per request.
- **No `[turso]` configuration (local mode):** `db.connect()` opens plain
  `sqlite3` exactly as today. The test suite and fresh installs use this mode.

## 5. Configuration and secrets

`config.toml` gains an optional section:

```toml
[turso]
url = "libsql://<database>-<org>.turso.io"
```

- `db_path` keeps its meaning: the local file, now the replica location when
  `[turso]` is present.
- The auth token is read from `TURSO_AUTH_TOKEN`, from the environment or from
  `.env` next to the working directory. This is the same mechanism as
  `DEEPSEEK_API_KEY` (`read_dotenv`, `deepseek.py`).
- If `[turso]` is present but the token is missing, startup fails with a
  message that names `TURSO_AUTH_TOKEN`. It never silently falls back to local
  mode, because that would split the data between devices without warning.
- Each device gets its own read-write token, so one device can be revoked
  without affecting the other.
- `config.toml` and `.env` are already git-ignored. `config.example.toml`
  documents the `[turso]` section commented out.

## 6. Code changes

All backend selection lives in `db.py`. Callers keep receiving a connection
that behaves like today's `sqlite3.Connection`.

- `db.connect()` accepts the Turso settings, passed down through the `Hub`
  (`core.py`) and the recommender (`recommend.py`), which already receive
  `db_path`.
  - No URL: `sqlite3.connect(...)` with `row_factory = sqlite3.Row`,
    unchanged.
  - With a URL: `libsql.connect(db_path, sync_url=url, auth_token=token)`,
    then `sync()`, then the same `PRAGMA foreign_keys = ON` and
    `executescript(SCHEMA)`.
- A thin adapter in `db.py` supplies whatever libsql lacks, so the queries in
  `library.py`, `core.py` and `recommend.py` stay as they are:
  - rows that support `row["column"]` and `dict(row)`
  - `cursor.lastrowid`, `executemany`, `executescript`
  - the `with conn:` commit/rollback block
- `errors.py` gains `DbUnreachable`. libsql network and authentication
  failures, including a failed `sync()`, are raised as it. `api.py` maps it to
  `503 db_unreachable` in its existing error table, next to `tv_unreachable`.
- `pyproject.toml` adds `libsql`. It is imported only when `[turso]` is
  configured, so local mode never needs it.

### Step zero: API check

Before the adapter is written, a throwaway script exercises each feature
listed above against a real Turso database, on the PC and on the phone:

- remote sync
- read-your-writes on the same connection
- `lastrowid`, `executemany`, `executescript`
- foreign keys
- a transaction that rolls back on an exception
- read-your-writes across a second replica after `sync()`

If transactions or read-your-writes are missing, implementation stops and
returns to design.

## 7. Migration of existing data

The PC database is the reference; the phone database holds no data to keep.

1. Stop tvhub on both devices.
2. Create the Turso database from a WAL-mode copy of the PC file, using the
   Platform API (`seed: database_upload`, then `POST /v1/upload`).
3. Verify that row counts per table match between the PC file and Turso, for
   all 13 tables.
4. On each device, rename the old file to `data/tvhub.local-backup.db`. The
   first start builds the replica from Turso. The PC backup is the rollback
   path.
5. Create one token per device and write it to that device's `.env`.

The Turso CLI requires WSL on Windows, which is not installed. The account and
the Platform API token are therefore created in the Turso web dashboard, and
everything else uses the Platform API over `curl`.

## 8. Testing

Automated, offline:

- The existing suite runs unchanged in local mode.
- Adapter tests: `row["x"]`, `dict(row)`, `lastrowid`, `executemany` and the
  `with conn:` rollback, run against a local libsql file with no sync URL.
- Configuration tests: `[turso]` without a token refuses to start, with a
  message naming `TURSO_AUTH_TOKEN`.
- API test: a `DbUnreachable` raised during a request returns
  `503 db_unreachable`.

Manual, against real Turso:

- Add a film to a playlist on the phone; refresh on the PC; it appears. Repeat
  the other way round.
- Phone in airplane mode: the UI shows the `db_unreachable` error, not a crash.
- Time three screens (Lookup, Playlists, Recommended) on the PC before and
  after, to confirm the per-request overhead is acceptable.

## 9. Risks

- `libsql` is at 0.1.x. Its API may differ from `sqlite3`; step zero confines
  that risk before any production code is written.
- Every `libsql` upgrade rebuilds from source on the phone (about 6 minutes).
- A `sync()` on every request adds latency. If timing shows it is too slow,
  the fallback is to sync at most once every few seconds. That trades
  freshness for speed and would be a new decision.
