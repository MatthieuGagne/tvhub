# Shared database on Turso Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let tvhub on the PC and on the phone share one database hosted on Turso, through an embedded replica on each device.

**Architecture:** `db.connect()` keeps returning a `sqlite3`-like connection. Without a `[turso]` config section it opens plain `sqlite3`, exactly as today. With one, it opens a `libsql` embedded replica, syncs it, and wraps it in a small adapter (`db.py`) that supplies `sqlite3.Row`-style rows, `sqlite3`-style exceptions, and `DbUnreachable` for network and auth failures. Nothing outside `db.py`, `config.py`, `errors.py`, `api.py` and the two `_db()` call sites changes.

**Tech Stack:** Python 3.13, `sqlite3`, `libsql` (PyPI, 0.1.x), FastAPI, pytest, `uv`.

**Spec:** `docs/superpowers/specs/2026-12-17-turso-shared-db-design.md`

## Global Constraints

- Free tier only (Turso free plan).
- Internet is assumed in Turso mode; no offline writes, no conflict resolution.
- No `[turso]` section → behaviour identical to today (plain `sqlite3`).
- The auth token comes from `TURSO_AUTH_TOKEN` (environment first, then `.env` in the working directory). It never goes in `config.toml` or git.
- `[turso]` present + token missing → startup fails with a message naming `TURSO_AUTH_TOKEN`. Never fall back to local mode silently.
- Network/auth failure → `DbUnreachable` → HTTP `503 {"error": "db_unreachable"}`.
- One read-write token per device.
- The Turso CLI needs WSL on Windows, which is not installed. All Turso administration uses the web dashboard plus the Platform API over `curl` (this replaces the spec's "turso CLI on the PC").
- Run tests with `uv run pytest`. The phone is reached with `ssh -p 8022 -i ~/.ssh/termux_phone u@localhost` after `adb forward tcp:8022 tcp:8022` (adb: `~/tools/platform-tools/adb.exe`).

## File Structure

| File | Responsibility | Change |
|---|---|---|
| `src/tvhub/config.py` | Parse `config.toml` | Add `TursoConfig`, `Config.turso`, token resolution |
| `src/tvhub/errors.py` | Shared exceptions | Add `DbUnreachable` |
| `src/tvhub/db.py` | Schema + connection factory | Add libsql backend and its `sqlite3`-compatible adapter |
| `src/tvhub/core.py` | `Hub` | Accept `turso`, pass it to `db.connect` and the recommender |
| `src/tvhub/recommend.py` | `RecommendationEngine` | Accept `turso`, pass it to `db.connect` |
| `src/tvhub/cli/common.py` | Object wiring | Pass `config.turso` to `Hub` |
| `src/tvhub/api.py` | HTTP error mapping | Map `DbUnreachable` → 503 `db_unreachable` |
| `config.example.toml` | Documented config | Commented `[turso]` section |
| `pyproject.toml` | Dependencies | Add `libsql` |
| `tests/test_config.py`, `tests/test_db.py`, `tests/test_api.py` | Tests | New cases below |

---

### Task 1: Turso account and libsql API check (throwaway)

Gate for the whole plan. Nothing here is committed except the findings section appended to this plan.

**Files:**
- Create (not committed): `C:/Users/mathd/tools/libsql_check.py`
- Modify: this plan, append `## Task 1 findings`

**Interfaces:**
- Produces: confirmed values for the names Task 3 relies on: `libsql.connect(database, sync_url=..., auth_token=...)`, `conn.sync()`, `cursor.description`, `cursor.lastrowid`, `conn.executemany`, `conn.executescript`, `conn.commit()`, `conn.rollback()`, plus the exception class and message text libsql raises for (a) an unreachable sync URL, (b) a bad token, (c) a foreign-key violation, (d) a `CHECK` violation.

- [ ] **Step 1: Account and Platform API token (user, in the browser)**

The user signs up at https://app.turso.tech with GitHub, then creates a Platform API token under *Settings › API Tokens*. They put it in the PC's `.env` as `TURSO_PLATFORM_TOKEN=...` (never in chat). Then:

```bash
export TURSO_PLATFORM_TOKEN=$(grep ^TURSO_PLATFORM_TOKEN= .env | cut -d= -f2-)
curl -s -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" https://api.turso.tech/v1/organizations | jq -r '.[].slug'
```
Expected: one slug (the account's personal org). Save it as `ORG`.

- [ ] **Step 2: Create a scratch database and a token**

```bash
ORG=<slug from step 1>
curl -s -X POST "https://api.turso.tech/v1/organizations/$ORG/databases" \
  -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "tvhub-scratch", "group": "default"}' | jq '.database.Hostname'
curl -s -X POST "https://api.turso.tech/v1/organizations/$ORG/databases/tvhub-scratch/auth/tokens" \
  -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" | jq -r .jwt > /tmp/scratch.jwt
```
Expected: a hostname like `tvhub-scratch-<org>.turso.io` and a non-empty JWT. If the `default` group does not exist, list groups with `GET /v1/organizations/$ORG/groups` and use the one returned.

- [ ] **Step 3: Write the check script**

`C:/Users/mathd/tools/libsql_check.py`:

```python
"""Throwaway: exercise every libsql feature tvhub's adapter relies on."""
import os
import sys
import tempfile
from pathlib import Path

import libsql

URL = sys.argv[1]  # libsql://tvhub-scratch-<org>.turso.io
TOKEN = os.environ["SCRATCH_TOKEN"]
tmp = Path(tempfile.mkdtemp())


def report(label, fn):
    try:
        print(f"OK   {label}: {fn()!r}")
    except Exception as e:  # noqa: BLE001 - recording every failure is the point
        print(f"FAIL {label}: {type(e).__module__}.{type(e).__name__}: {e}")


conn = libsql.connect(str(tmp / "r.db"), sync_url=URL, auth_token=TOKEN)
report("sync", conn.sync)
report("pragma fk", lambda: conn.execute("PRAGMA foreign_keys = ON").fetchall())
report("executescript", lambda: conn.executescript(
    "CREATE TABLE IF NOT EXISTS p (id INTEGER PRIMARY KEY, n TEXT NOT NULL CHECK (n <> ''));"
    "CREATE TABLE IF NOT EXISTS c (id INTEGER PRIMARY KEY, p_id INTEGER NOT NULL REFERENCES p(id));"
))
report("commit", conn.commit)
cur = conn.execute("INSERT INTO p (n) VALUES ('a')")
report("lastrowid", lambda: cur.lastrowid)
report("description", lambda: cur.description)
report("read-your-write", lambda: conn.execute("SELECT id, n FROM p").fetchall())
report("description on select", lambda: conn.execute("SELECT id, n FROM p").description)
report("executemany", lambda: conn.executemany("INSERT INTO p (n) VALUES (?)", [("b",), ("c",)]))
report("commit 2", conn.commit)
report("fk violation", lambda: conn.execute("INSERT INTO c (p_id) VALUES (999)"))
report("rollback", conn.rollback)
report("check violation", lambda: conn.execute("INSERT INTO p (n) VALUES ('')"))
report("rollback 2", conn.rollback)
conn.execute("INSERT INTO p (n) VALUES ('rolled-back')")
report("rollback discards", lambda: (conn.rollback(), conn.execute(
    "SELECT count(*) FROM p WHERE n = 'rolled-back'").fetchall())[1])

other = libsql.connect(str(tmp / "r2.db"), sync_url=URL, auth_token=TOKEN)
report("second replica sees writes", lambda: (other.sync(), other.execute(
    "SELECT n FROM p ORDER BY id").fetchall())[1])

report("unreachable", lambda: libsql.connect(
    str(tmp / "u.db"), sync_url="libsql://127.0.0.1:9", auth_token="x").sync())
report("bad token", lambda: libsql.connect(
    str(tmp / "b.db"), sync_url=URL, auth_token="not-a-token").sync())
report("local file, no sync url", lambda: libsql.connect(str(tmp / "l.db")).execute("SELECT 1").fetchall())
```

- [ ] **Step 4: Run it on the PC**

```bash
SCRATCH_TOKEN=$(cat /tmp/scratch.jwt) uv run --with libsql python C:/Users/mathd/tools/libsql_check.py "libsql://<hostname from step 2>"
```
Expected: every line `OK` except `fk violation`, `check violation`, `unreachable` and `bad token`, which must be `FAIL` and print an exception class and message.

- [ ] **Step 5: Run it on the phone**

```bash
scp -P 8022 -i ~/.ssh/termux_phone C:/Users/mathd/tools/libsql_check.py u@localhost:
ssh -p 8022 -i ~/.ssh/termux_phone u@localhost \
  "cd ~/tvhub && SCRATCH_TOKEN=$(cat /tmp/scratch.jwt) uv run --with libsql python ~/libsql_check.py libsql://<hostname>"
```
Expected: the same output as the PC. The first run rebuilds libsql (about 6 minutes).

- [ ] **Step 6: Gate and record**

Append `## Task 1 findings` to this plan, containing the output of both runs verbatim and the four exception class names.

**Stop and return to design** if any of these is `FAIL`: `sync`, `executescript`, `lastrowid`, `read-your-write`, `rollback discards`, `second replica sees writes`, `local file, no sync url`.

Also stop if `fk violation` does *not* fail. That means foreign keys are not enforced.

Then delete the scratch database:
```bash
curl -s -X DELETE "https://api.turso.tech/v1/organizations/$ORG/databases/tvhub-scratch" -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN"
```

- [ ] **Step 7: Commit the findings**

```bash
git add docs/superpowers/plans/2026-12-17-turso-shared-db.md
git commit -m "docs: record libsql API check findings for Turso plan"
```

---

### Task 2: `[turso]` configuration and token resolution

**Files:**
- Modify: `src/tvhub/config.py`
- Modify: `config.example.toml`
- Test: `tests/test_config.py`

**Interfaces:**
- Consumes: `read_dotenv(path: Path) -> dict[str, str]` from `src/tvhub/deepseek.py:41` (existing; `deepseek.py` imports nothing from `tvhub`, so there is no import cycle).
- Produces:
  - `TursoConfig(url: str, auth_token: str)`, a frozen dataclass. `auth_token` is excluded from `repr`.
  - `Config.turso: TursoConfig | None = None`
  - `load_config(path: Path, env_file: Path = Path(".env")) -> Config`. Raises `ValueError` naming `TURSO_AUTH_TOKEN` when `[turso]` has a url but no token is found.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_config.py`:

```python
def test_no_turso_section_means_local_mode(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('port = 9000\n', encoding="utf-8")
    assert load_config(p, env_file=tmp_path / "none.env").turso is None


def test_turso_token_read_from_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("TURSO_AUTH_TOKEN=from-file\n", encoding="utf-8")
    cfg = load_config(p, env_file=env)
    assert cfg.turso is not None
    assert cfg.turso.url == "libsql://db-org.turso.io"
    assert cfg.turso.auth_token == "from-file"
    assert "from-file" not in repr(cfg)


def test_turso_env_var_wins_over_dotenv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TURSO_AUTH_TOKEN", "from-env")
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    env = tmp_path / ".env"
    env.write_text("TURSO_AUTH_TOKEN=from-file\n", encoding="utf-8")
    assert load_config(p, env_file=env).turso.auth_token == "from-env"


def test_turso_without_token_refuses_to_start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)
    p = tmp_path / "config.toml"
    p.write_text('[turso]\nurl = "libsql://db-org.turso.io"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="TURSO_AUTH_TOKEN"):
        load_config(p, env_file=tmp_path / "none.env")
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `uv run pytest tests/test_config.py -v`
Expected: the 4 new tests FAIL with `TypeError: load_config() got an unexpected keyword argument 'env_file'`; the existing ones pass.

- [ ] **Step 3: Implement**

In `src/tvhub/config.py`, add `import os` and `from .deepseek import read_dotenv`, then add above `Config`:

```python
@dataclass(frozen=True)
class TursoConfig:
    url: str
    auth_token: str = field(repr=False)
```

Add the field to `Config` after `recommend`:

```python
    turso: TursoConfig | None = None
```

Change the signature and add the parsing before the final `return` of `load_config`:

```python
def load_config(path: Path, env_file: Path = Path(".env")) -> Config:
```

```python
    turso = None
    if url := data.get("turso", {}).get("url"):
        token = os.environ.get("TURSO_AUTH_TOKEN") or read_dotenv(env_file).get("TURSO_AUTH_TOKEN")
        if not token:
            raise ValueError(
                f"{path}: [turso] is configured but TURSO_AUTH_TOKEN is not set "
                f"(environment or {env_file})."
            )
        turso = TursoConfig(url=str(url), auth_token=token)
```

Pass `turso=turso` in the returned `Config(...)`.

In `config.example.toml`, append:

```toml
# Shared database on Turso (optional). Without this section tvhub uses the
# local SQLite file at db_path. With it, db_path holds a local replica and the
# token comes from TURSO_AUTH_TOKEN (environment variable or .env file).
# [turso]
# url = "libsql://tvhub-<org>.turso.io"
```

- [ ] **Step 4: Run the tests**

Run: `uv run pytest tests/test_config.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/config.py config.example.toml tests/test_config.py
git commit -m "feat: optional [turso] config section with TURSO_AUTH_TOKEN"
```

---

### Task 3: libsql backend and `sqlite3`-compatible adapter in `db.py`

**Files:**
- Modify: `src/tvhub/errors.py`
- Modify: `src/tvhub/db.py`
- Modify: `pyproject.toml` (add `"libsql>=0.1.11"` to `dependencies`; then `uv lock`)
- Test: `tests/test_db.py`

**Interfaces:**
- Consumes: `TursoConfig` (Task 2). Task 1 findings: exception classes and messages.
- Produces:
  - `errors.DbUnreachable(Exception)`
  - `db.connect(path: Path, turso: TursoConfig | None = None) -> sqlite3.Connection | LibsqlConnection`
  - `db.LibsqlConnection`: `execute`, `executemany`, `executescript`, `commit`, `rollback`, `close`, `__enter__`, `__exit__`. The context manager commits on success and rolls back on exception, without closing, like `sqlite3`.
  - `db.Row`: `row["col"]`, `row[0]`, `keys()`, iteration, `len()`, `dict(row)`.
  - `db._open_libsql(path: Path, sync_url: str | None, auth_token: str | None) -> LibsqlConnection`. Internal, used by tests to run the adapter on a local libsql file without a network.

- [ ] **Step 1: Write the failing tests**

In `tests/test_db.py`, add a fixture so the existing constraint tests run on both backends, plus adapter and error tests. Replace each `db.connect(tmp_path / "t.db")` in `test_foreign_keys_enforced` and `test_session_status_is_constrained` with `open_db(tmp_path / "t.db")`, and add the parameter `open_db` to both functions:

```python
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


def test_unreachable_turso_raises_db_unreachable(tmp_path: Path) -> None:
    from tvhub.config import TursoConfig

    with pytest.raises(DbUnreachable):
        db.connect(tmp_path / "r.db", TursoConfig(url="libsql://127.0.0.1:9", auth_token="x"))
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `uv run pytest tests/test_db.py -v`
Expected: FAIL with `ImportError: cannot import name 'DbUnreachable'`.

- [ ] **Step 3: Add `DbUnreachable`**

Append to `src/tvhub/errors.py`:

```python
class DbUnreachable(Exception):
    """The shared (Turso) database cannot be reached or rejected our credentials."""
```

- [ ] **Step 4: Implement the backend and adapter**

Replace `connect()` at the end of `src/tvhub/db.py` with the code below. `_SQL_ERROR_MARKERS` and `_NETWORK_ERROR_MARKERS` hold the substrings Task 1 recorded for constraint and network/auth failures. The values shown are the expected ones; replace them with the recorded messages if they differ.

```python
from collections.abc import Iterable, Iterator, Sequence
from typing import Any

from .config import TursoConfig
from .errors import DbUnreachable

# Substrings of libsql exception messages (lower-cased), from the Task 1 findings.
_SQL_ERROR_MARKERS = ("constraint failed",)
_NETWORK_ERROR_MARKERS = ("connect", "connection", "timed out", "dns", "http", "hrana", "unauthorized", "401", "403")


def init_schema(conn: Any) -> None:
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)


def connect(path: Path, turso: TursoConfig | None = None) -> "sqlite3.Connection | LibsqlConnection":
    path.parent.mkdir(parents=True, exist_ok=True)
    if turso is None:
        conn = sqlite3.connect(path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
    else:
        conn = _open_libsql(path, turso.url, turso.auth_token)
        conn.sync()
    init_schema(conn)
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


def _translate(exc: Exception) -> Exception:
    message = str(exc).lower()
    if any(m in message for m in _SQL_ERROR_MARKERS):
        return sqlite3.IntegrityError(str(exc))
    if any(m in message for m in _NETWORK_ERROR_MARKERS):
        return DbUnreachable(str(exc))
    return sqlite3.OperationalError(str(exc))


class _Cursor:
    def __init__(self, raw: Any) -> None:
        self._raw = raw
        names = [d[0] for d in (raw.description or ())]
        self._index = {name: i for i, name in enumerate(names)}

    @property
    def lastrowid(self) -> int | None:
        return self._raw.lastrowid

    @property
    def rowcount(self) -> int:
        return self._raw.rowcount

    def fetchone(self) -> Row | None:
        values = self._raw.fetchone()
        return None if values is None else Row(self._index, values)

    def fetchall(self) -> list[Row]:
        return [Row(self._index, v) for v in self._raw.fetchall()]

    def __iter__(self) -> Iterator[Row]:
        return iter(self.fetchall())


class LibsqlConnection:
    def __init__(self, raw: Any) -> None:
        self._raw = raw

    def _call(self, fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except (sqlite3.Error, DbUnreachable):
            raise
        except Exception as exc:  # libsql raises its own classes; translate them once, here
            raise _translate(exc) from exc

    def sync(self) -> None:
        try:
            self._raw.sync()
        except Exception as exc:
            raise DbUnreachable(str(exc)) from exc

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _Cursor:
        return _Cursor(self._call(self._raw.execute, sql, tuple(params)))

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> None:
        self._call(self._raw.executemany, sql, [tuple(p) for p in seq])

    def executescript(self, script: str) -> None:
        self._call(self._raw.executescript, script)

    def commit(self) -> None:
        self._call(self._raw.commit)

    def rollback(self) -> None:
        self._call(self._raw.rollback)

    def close(self) -> None:
        self._raw.close()

    def __enter__(self) -> "LibsqlConnection":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()


def _open_libsql(path: Path, sync_url: str | None, auth_token: str | None) -> LibsqlConnection:
    import libsql  # only needed in Turso mode and by its tests

    try:
        if sync_url is None:
            raw = libsql.connect(str(path))
        else:
            raw = libsql.connect(str(path), sync_url=sync_url, auth_token=auth_token)
    except Exception as exc:
        raise DbUnreachable(str(exc)) from exc
    return LibsqlConnection(raw)
```

In Turso mode, `init_schema` runs `CREATE TABLE IF NOT EXISTS` against the primary on every connection. The timing check in Task 5 covers its cost.

`connect()` raises `DbUnreachable` from `sync()` when Turso is down. `_open_libsql()` raises it when the replica cannot even open.

Then add `"libsql>=0.1.11",` to `dependencies` in `pyproject.toml` and run `uv lock`.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_db.py -v`
Expected: every test PASS for both `[sqlite]` and `[libsql]`, plus `test_unreachable_turso_raises_db_unreachable`.

If a `[libsql]` case fails on an exception type, compare the raised message with Task 1's findings and fix the marker tuples. Do not touch the test.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/errors.py src/tvhub/db.py pyproject.toml uv.lock tests/test_db.py
git commit -m "feat: libsql embedded-replica backend behind db.connect"
```

---

### Task 4: Wire Turso through Hub, recommender, CLI and API

**Files:**
- Modify: `src/tvhub/core.py:102-140` (`Hub.__init__`, `Hub._db`)
- Modify: `src/tvhub/recommend.py:172-198` (`RecommendationEngine.__init__`, `_db`)
- Modify: `src/tvhub/cli/common.py` (`make_hub`)
- Modify: `src/tvhub/api.py:52` (`_ERRORS`)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `db.connect(path, turso)` and `errors.DbUnreachable` (Task 3); `Config.turso` (Task 2).
- Produces: `Hub(..., turso: TursoConfig | None = None)` and `RecommendationEngine(..., turso: TursoConfig | None = None)`, both keyword-only. The API answers `503 {"error": "db_unreachable", "detail": ...}`.

- [ ] **Step 1: Write the failing API test**

Append to `tests/test_api.py`:

```python
def test_db_unreachable_is_503(setup, monkeypatch) -> None:
    from tvhub.errors import DbUnreachable

    client, _ = setup

    def down() -> list[dict]:
        raise DbUnreachable("turso down")

    monkeypatch.setattr(Hub, "playlists", lambda self: down())
    resp = client.get("/api/playlists")
    assert resp.status_code == 503
    assert resp.json() == {"error": "db_unreachable", "detail": "turso down"}
```

- [ ] **Step 2: Run it and confirm it fails**

Run: `uv run pytest tests/test_api.py::test_db_unreachable_is_503 -v`
Expected: FAIL because the unhandled exception propagates out of `TestClient` with a 500.

- [ ] **Step 3: Implement**

`src/tvhub/api.py`: import `DbUnreachable` from `.errors` and add it as the first entry of `_ERRORS`:

```python
    (DbUnreachable, 503, "db_unreachable"),
```

`src/tvhub/core.py`: add the keyword parameter `turso: TursoConfig | None = None` after `recommend_config`, import `TursoConfig` from `.config`, store `self.turso = turso`, pass `turso=turso` to `RecommendationEngine(...)`, and in `_db` call `db.connect(self.db_path, self.turso)`.

`src/tvhub/recommend.py`: add the keyword parameter `turso: TursoConfig | None = None` to `RecommendationEngine.__init__`, store `self.turso = turso`, and in `_db` call `db.connect(self.db_path, self.turso)`. `TursoConfig` is already importable from `.config`, next to `RecommendConfig`.

`src/tvhub/cli/common.py`, in `make_hub`, add:

```python
        turso=config.turso,
```

- [ ] **Step 4: Run the full test suite once**

Run: `uv run pytest -q`
Expected: all PASS. This is the only full-suite run in the plan, because `Hub` and `RecommendationEngine` signatures are used across `test_core`, `test_api`, `test_recommend`, `test_recommend_api` and `test_library`.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/core.py src/tvhub/recommend.py src/tvhub/cli/common.py src/tvhub/api.py tests/test_api.py
git commit -m "feat: use the Turso replica when [turso] is configured; 503 db_unreachable"
```

---

### Task 5: Migrate the data and switch both devices (manual, with the user)

**Files:**
- No source changes. `config.toml` and `.env` on each device (both git-ignored).

**Interfaces:**
- Consumes: everything above, merged and pulled on the PC and the phone.

- [ ] **Step 1: Baseline timings on the PC (before switching)**

With tvhub running on the PC in local mode:
```bash
for p in /api/playlists /api/diary /api/recommendations; do
  curl -s -o /dev/null -w "$p %{time_total}\n" http://localhost:8765$p
done
```
Record the three numbers. If one of these paths 404s, use `grep -n '@app.get' src/tvhub/api.py` to find the matching list endpoint.

- [ ] **Step 2: Stop tvhub on both devices**

PC: `o2ctl services stop tvhub`. Phone: `ssh ... 'pkill -f "tvhub serve"'`.

- [ ] **Step 3: Prepare and upload the PC database**

```bash
cp data/tvhub.db /tmp/tvhub-upload.db
uv run python -c "import sqlite3; c=sqlite3.connect('/tmp/tvhub-upload.db'); print(c.execute(\"PRAGMA journal_mode='wal'\").fetchone()); c.execute('PRAGMA wal_checkpoint(truncate)'); c.close()"
curl -s -X POST "https://api.turso.tech/v1/organizations/$ORG/databases" \
  -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" -H "Content-Type: application/json" \
  -d '{"name": "tvhub", "group": "default", "seed": {"type": "database_upload"}}' | jq -r '.database.Hostname'
curl -s -X POST "https://api.turso.tech/v1/organizations/$ORG/databases/tvhub/auth/tokens" \
  -H "Authorization: Bearer $TURSO_PLATFORM_TOKEN" | jq -r .jwt > /tmp/upload.jwt
curl -s -X POST "https://<hostname>/v1/upload" -H "Authorization: Bearer $(cat /tmp/upload.jwt)" \
  --data-binary @/tmp/tvhub-upload.db
```
Expected: the first command prints `('wal',)`; the hostname is `tvhub-<org>.turso.io`; the upload returns HTTP 200.

- [ ] **Step 4: Verify row counts**

```bash
uv run python - <<'EOF'
import os, sqlite3, tempfile, libsql
url, token = "libsql://<hostname>", open("/tmp/upload.jwt").read().strip()
local = sqlite3.connect("data/tvhub.db")
remote = libsql.connect(os.path.join(tempfile.mkdtemp(), "v.db"), sync_url=url, auth_token=token); remote.sync()
tables = [r[0] for r in local.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
bad = [(t, a, b) for t in tables
       if (a := local.execute(f"SELECT count(*) FROM {t}").fetchone()[0])
       != (b := remote.execute(f"SELECT count(*) FROM {t}").fetchone()[0])]
print(len(tables), "tables;", "MISMATCH " + repr(bad) if bad else "all counts match")
EOF
```
Expected: `13 tables; all counts match`. On any mismatch, stop: delete the Turso database and repeat step 3.

- [ ] **Step 5: One token per device, config, local backup**

Mint two tokens (`.../databases/tvhub/auth/tokens`), one per device. Delete `/tmp/upload.jwt`. On each device:
- `.env`: add `TURSO_AUTH_TOKEN=<that device's token>`
- `config.toml`: add
  ```toml
  [turso]
  url = "libsql://<hostname>"
  ```
- `mv data/tvhub.db data/tvhub.local-backup.db`

On the phone, run `git pull` in `~/tvhub` and `uv sync --python "$(command -v python)"` first, so libsql is installed into tvhub's environment.

- [ ] **Step 6: Start both servers and run the manual checks**

PC: `uv run tvhub serve` (supervised service `tvhub`). Phone: the start command from the README/Termux notes, with `PATH=$HOME/.local/bin:$PATH`.

Expected log line on each device: `Application startup complete.`

Then, each one confirmed against the real UI:
1. Phone: add a film to a playlist. PC: refresh the Playlists screen; the film is there.
2. PC: add a diary entry. Phone: refresh Diary; the entry is there.
3. Phone in airplane mode: open Playlists; the UI shows the `db_unreachable` error instead of crashing. Airplane mode off: the screen loads again.
4. Repeat step 1's timing loop on the PC and compare with the baseline. Report the numbers to the user. If the slowdown is unacceptable, the spec's fallback (sync at most every few seconds) is a new decision for the user, not part of this plan.

- [ ] **Step 7: Clean up**

Delete `C:/Users/mathd/tools/libsql_check.py`, `/tmp/tvhub-upload.db`, `/tmp/scratch.jwt`, and `~/libsql_check.py` on the phone. Keep `data/tvhub.local-backup.db` on the PC until the user says otherwise.

## Task 1 findings

Run 2026-12-17 against `libsql://tvhub-scratch-matthieugagne.aws-ca-central-1.turso.io` (group `default`, `aws-ca-central-1`, Montreal), libsql 0.1.11. PC (Windows x64) and phone (Termux aarch64) gave identical results:

```
OK   sync: None
OK   pragma fk: None
OK   executescript: None
OK   commit: None
OK   lastrowid: 1
OK   description: ()
OK   read-your-write: [(1, 'a')]
OK   description on select: (('id', None, None, None, None, None, None), ('n', None, None, None, None, None, None))
OK   executemany: <builtins.Cursor object at 0x…>
OK   commit 2: None
FAIL fk violation: builtins.ValueError: Hrana: `stream error: `Error { message: "SQLite error: FOREIGN KEY constraint failed", code: "SQLITE_CONSTRAINT" }``
OK   rollback: None
FAIL check violation: builtins.ValueError: Hrana: `stream error: `Error { message: "SQLite error: CHECK constraint failed: n <> ''", code: "SQLITE_CONSTRAINT" }``
OK   rollback 2: None
OK   rollback discards: [(0,)]
OK   second replica sees writes: [('a',), ('b',), ('c',)]
FAIL unreachable: builtins.ValueError: sync error: http dispatch error: error trying to connect: tcp connect error: No connection could be made because the target machine actively refused it. (os error 10061)
FAIL bad token: builtins.ValueError: sync error: failed to pull db export: status=400 Bad Request, error={"error":"JWT error: InvalidToken"}
OK   local file, no sync url: [(1,)]
```

(Phone: `os error 111` "Connection refused" for `unreachable`; otherwise identical.)

Gate: passed. Every gated item is `OK`; foreign keys are enforced (on the primary).

Exception classes: libsql raises `builtins.ValueError` for **every** failure (constraint, network, auth). It must never escape the adapter untranslated: `api.py` maps `ValueError` to 400 `bad_request`.

Markers for Task 3 (replace the plan's guessed tuples with these):

```python
_SQL_ERROR_MARKERS = ("constraint failed",)
_NETWORK_ERROR_MARKERS = (
    "sync error", "dispatch error", "tcp connect", "connection refused", "connection reset",
    "timed out", "dns", "jwt", "unauthorized", "status=401", "status=403", "status=5",
)
```

`"hrana"` and `"stream error"` are deliberately excluded. They prefix every error returned by the remote primary, including SQL errors such as constraint and syntax failures, so they do not indicate a network problem.
