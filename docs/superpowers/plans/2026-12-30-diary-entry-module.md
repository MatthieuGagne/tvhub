# One diary-entry module Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One module, `src/tvhub/diary_entry.py`, owns a **Diary entry**'s editable fields, the row ↔ `LogRequest` conversion with one tag rule, and the update/dirty transition (#262, with #116 item 6).

**Architecture:** `diary_entry.py` holds `EDITABLE_COLUMNS`, `clean_tags`, `from_row`, `insert` and `update`, and imports neither `syncstate` nor `library`. `syncstate` keeps the sync-side transitions and imports the column list. API, CLI, `watch`, `core` and `lbsync` call `diary_entry` and handle only `LogRequest`. The API's two request bodies share one `log_request(watched_date)` method.

**Tech Stack:** Python 3, sqlite3, FastAPI/pydantic, pytest (`-n auto`), uv.

**Spec:** `docs/superpowers/specs/2026-12-30-diary-entry-module-design.md`

## Global Constraints

- Clean cutover: delete `library.insert_diary_entry`, `library.update_diary_entry`, `library.diary_log_request`, `lbsync.request_from_row`, `syncstate.edited` and `syncstate.EDITABLE_COLUMNS`. No aliases or re-exports. Migrate every caller, tests included.
- Tag rule: strip each tag, drop empty ones. `clean_tags` is the only place that does it.
- `diary_entry.py` imports neither `syncstate` nor `library`.
- `frontend/openapi.json` and `frontend/src/lib/api.gen.ts` stay byte-identical after `uv run tvhub openapi` (ADR 0004; CI runs `git diff --exit-code` on them).
- Tests stay worker-safe: `tmp_path` only.
- Run every command from the worktree root `C:/Code/tvhub/.worktrees/262-diary-entry`. Commit with `git commit` there, never on `master`.

## File Structure

- Create `src/tvhub/diary_entry.py`: the editable record (columns, tag rule, codec, insert/update with the dirty transition).
- Create `tests/test_diary_entry.py`: tests for the tag rule, decoding and the update transition.
- Modify `src/tvhub/syncstate.py`: drop `EDITABLE_COLUMNS` and `edited`, and import the columns from `diary_entry`.
- Modify `src/tvhub/library.py`: drop the three diary write/convert functions.
- Modify `src/tvhub/watch.py`, `src/tvhub/core.py`, `src/tvhub/lbsync.py`, `src/tvhub/cli/common.py`, `src/tvhub/api.py`: call sites.
- Modify `tests/test_sql_ownership.py`: add `diary_entry.py` to `OWNERS`.
- Modify every test that calls the removed names (listed in Task 2).

---

### Task 1: `diary_entry` module with the one tag rule and the dirty transition

**Files:**
- Create: `src/tvhub/diary_entry.py`
- Create: `tests/test_diary_entry.py`
- Modify: `tests/test_sql_ownership.py:9-12`

**Interfaces:**
- Produces:
  - `EDITABLE_COLUMNS: tuple[str, ...]`
  - `clean_tags(tags: Iterable[str]) -> tuple[str, ...]`
  - `from_row(row: Mapping[str, Any]) -> LogRequest`
  - `insert(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int`
  - `update(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool`

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_diary_entry.py
from datetime import date

import pytest

from tvhub import db, diary_entry, identity, syncstate
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    try:
        with c:
            fid = identity.find_or_create(c, title="Alien", year=1979, letterboxd_slug="alien")
            diary_entry.insert(c, fid, LogRequest(date(2026, 12, 1), tags=("a", "b")), origin="app")
        yield c
    finally:
        c.close()


def stored(conn, entry_id=1):
    return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


@pytest.mark.parametrize(
    ("tags", "expected"),
    [(["a", "", "b"], ("a", "b")), ([" a ", " b"], ("a", "b")), (["", " "], ()), ([], ())],
)
def test_clean_tags_strips_and_drops_empty(tags, expected) -> None:
    assert diary_entry.clean_tags(tags) == expected


@pytest.mark.parametrize(("raw", "expected"), [("a,,b", ("a", "b")), (" a , b ", ("a", "b")), ("", ()), (None, ())])
def test_from_row_applies_the_tag_rule(conn, raw, expected) -> None:
    conn.execute("UPDATE diary_entry SET tags = ? WHERE id = 1", (raw,))
    assert diary_entry.from_row(stored(conn)).tags == expected


def test_insert_then_from_row_round_trips(conn) -> None:
    req = LogRequest(date(2026, 12, 2), rating=3.5, review="Fine.", liked=True, rewatch=True, tags=("x", "y"))
    entry_id = diary_entry.insert(conn, stored(conn)["film_id"], req, origin="app")
    assert diary_entry.from_row(stored(conn, entry_id)) == req


def test_update_marks_synced_entry_dirty(conn) -> None:
    syncstate.posted(conn, 1, NOW, "https://boxd.it/abc")
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is True
    assert stored(conn)["rating"] == 4.0
    assert syncstate.current_state(conn, 1) == "dirty"


def test_update_leaves_pending_entry_pending(conn) -> None:
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is True
    assert syncstate.current_state(conn, 1) == "pending"


def test_update_refuses_deleted_entry(conn) -> None:
    syncstate.deleted(conn, 1)
    assert diary_entry.update(conn, 1, LogRequest(date(2026, 12, 1), rating=4.0)) is False
    assert stored(conn)["rating"] is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run pytest tests/test_diary_entry.py -n0 -q`
Expected: collection error, `ImportError: cannot import name 'diary_entry' from 'tvhub'`.

- [ ] **Step 3: Write the module**

```python
# src/tvhub/diary_entry.py
"""A Diary entry's editable record: its fields, their row <-> LogRequest conversion and the edit transition."""

import sqlite3
from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any

from .models import LogRequest

EDITABLE_COLUMNS = ("watched_date", "rating", "liked", "rewatch", "review_text", "tags")


def clean_tags(tags: Iterable[str]) -> tuple[str, ...]:
    """The one tag rule: strip each tag and drop empty ones."""
    return tuple(t for t in (tag.strip() for tag in tags) if t)


def from_row(row: Mapping[str, Any]) -> LogRequest:
    """The editable fields of a diary_entry row (or one selecting d.*), as update takes them."""
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=clean_tags((row["tags"] or "").split(",")),
    )


def _values(req: LogRequest) -> tuple:
    """req's values in EDITABLE_COLUMNS order."""
    return (
        req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch), req.review,
        ",".join(req.tags) or None,
    )


def insert(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int:
    """Insert a new diary entry; the caller applies the rewatch and playlist rules."""
    cur = conn.execute(
        f"""INSERT INTO diary_entry (film_id, {", ".join(EDITABLE_COLUMNS)}, origin)
           VALUES (?, {", ".join("?" for _ in EDITABLE_COLUMNS)}, ?)""",
        (film_id, *_values(req), origin),
    )
    return cur.lastrowid


def update(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool:
    """Overwrite an entry's editable fields; one already on Letterboxd becomes dirty. False if gone or deleted."""
    cur = conn.execute(
        f"""UPDATE diary_entry SET {", ".join(f"{col} = ?" for col in EDITABLE_COLUMNS)}
           WHERE id = ? AND lb_sync_state != 'deleted'""",
        (*_values(req), entry_id),
    )
    if cur.rowcount != 1:
        return False
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'dirty' WHERE id = ? AND lb_sync_state IN ('synced', 'syncing')",
        (entry_id,),
    )
    return True
```

In `tests/test_sql_ownership.py`, add `"diary_entry.py"` to `OWNERS`:

```python
OWNERS = {
    "db.py", "diary_entry.py", "library.py", "identity.py", "idempotency.py", "offers.py", "play_session.py",
    "syncstate.py", "reco/artifacts.py",
}
```

- [ ] **Step 4: Run them to verify they pass**

Run: `uv run pytest tests/test_diary_entry.py tests/test_sql_ownership.py -q`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/diary_entry.py tests/test_diary_entry.py tests/test_sql_ownership.py
git commit -m "Add diary_entry: editable record, one tag rule, edit transition (#262)"
```

---

### Task 2: Move every caller onto `diary_entry` and delete the old copies

**Files:**
- Modify: `src/tvhub/syncstate.py` (remove `EDITABLE_COLUMNS` at :21 and `edited` at :149-154; `edit_applied` at :131 uses `diary_entry.EDITABLE_COLUMNS`)
- Modify: `src/tvhub/library.py` (remove `insert_diary_entry` :604-616, `update_diary_entry` :623-633, `diary_log_request` :636-645; drop imports that become unused)
- Modify: `src/tvhub/watch.py:41-46`
- Modify: `src/tvhub/core.py:841-855`
- Modify: `src/tvhub/lbsync.py:18-26,143,147`
- Modify: `src/tvhub/cli/common.py:45-46`
- Tests: `tests/test_core.py`, plus the call-site migration in `tests/test_api.py`, `test_cli_reco.py`, `test_core.py`, `test_lbsync.py`, `test_library.py`, `test_reco_build.py`, `test_reco_labels.py`, `test_recommend.py`, `test_recommend_api.py`, `test_similar.py`, `test_syncstate.py`

**Interfaces:**
- Consumes: everything Task 1 produces.
- Produces: no new names; the removed names are gone.

- [ ] **Step 1: Write the failing behaviour test**

`Hub.edit_diary` re-saved `""` tags from a stored `"a,,b"` (spec, Behaviour changes). Add to `tests/test_core.py` after `test_edit_diary_returns_state_after_inline_sync`:

```python
def test_edit_diary_drops_empty_stored_tags(env) -> None:
    hub, _, runner, _ = env
    entry_id = unposted_entry(hub, runner)
    with hub._db() as conn:
        conn.execute("UPDATE diary_entry SET tags = 'a,,b' WHERE id = ?", (entry_id,))
    assert hub.edit_diary(entry_id, rating=2.5).tags == "a,b"
```

`DiaryEntry.tags` (`src/tvhub/schemas.py:60`) is the stored string, `str | None`.

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_core.py::test_edit_diary_drops_empty_stored_tags -n0 -q`
Expected: FAIL, `'a,,b' != 'a,b'`.

- [ ] **Step 3: Migrate the source callers**

`src/tvhub/syncstate.py`: delete the `EDITABLE_COLUMNS = ...` line and the whole `edited` function. Add `diary_entry` to the existing import (`from . import diary_entry, play_session`). In `edit_applied`, change both uses:

```python
def edit_applied(conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> bool:
    unchanged = " AND ".join(f"{col} IS ?" for col in diary_entry.EDITABLE_COLUMNS)
    cur = conn.execute(
        f"""UPDATE diary_entry SET lb_sync_state = 'synced', lb_synced_at = ?, lb_error = NULL, lb_claimed_at = NULL
            WHERE id = ? AND lb_sync_state = 'dirty' AND {unchanged}""",
        (now, row["id"], *(row[col] for col in diary_entry.EDITABLE_COLUMNS)),
    )
```

`src/tvhub/library.py`: delete `insert_diary_entry`, `update_diary_entry` and `diary_log_request`. Remove `LogRequest` from the `.models` import and `date` from the `datetime` import if nothing else in the file uses them (`rg -n "LogRequest|\bdate\(" src/tvhub/library.py`). Keep `from . import syncstate` if `log_result`/`delete_diary_entry` still use it.

`src/tvhub/watch.py`:

```python
def _write_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest) -> int:
    previous = library.latest_diary_entry(conn, film_id) if req.rewatch else None
    if previous is not None:
        diary_entry.update(conn, previous["id"], req)
        return previous["id"]
    return diary_entry.insert(conn, film_id, req, "app")
```

Then add `diary_entry` to watch.py's `from . import ...` line.

`src/tvhub/core.py`: in `update_diary`, use `if not diary_entry.update(conn, entry_id, req):`. In `edit_diary`, use `diary_entry.update(conn, entry_id, replace(diary_entry.from_row(row), **changes))`. Add `diary_entry` to core.py's `from . import ...` line.

`src/tvhub/lbsync.py`: delete `request_from_row`. Change lines 143 and 147 to `diary_entry.from_row(row)`. Replace `from . import identity` with `from . import diary_entry, identity`. Remove the `LogRequest` and `date` imports if they become unused.

`src/tvhub/cli/common.py`:

```python
def split_tags(value: str) -> tuple[str, ...]:
    return diary_entry.clean_tags(value.split(","))
```

Then add `from .. import diary_entry`.

- [ ] **Step 4: Migrate the tests (mechanical, no aliases)**

In each test file, replace:
- `library.insert_diary_entry(` → `diary_entry.insert(`
- `library.update_diary_entry(` → `diary_entry.update(`
- `syncstate.edited(conn, 1)` → `syncstate.claim_change` setup is not needed; use `conn.execute("UPDATE diary_entry SET lb_sync_state = 'dirty' WHERE id = 1")` in `tests/test_syncstate.py` at :57, :62, :71. These tests are about `claim_change`/`edit_applied`, not about how an entry gets dirty, which `test_diary_entry.py` now covers.

Add `diary_entry` to each file's `from tvhub import ...` line, and drop `library` where it is no longer used. Find every site with:

Run: `rg -n "insert_diary_entry|update_diary_entry|diary_log_request|request_from_row|syncstate\.edited|syncstate\.EDITABLE_COLUMNS" src tests`
Expected afterwards: no output.

- [ ] **Step 5: Run the affected tests**

Run: `uv run pytest tests/test_core.py tests/test_diary_entry.py tests/test_syncstate.py tests/test_lbsync.py tests/test_library.py tests/test_sql_ownership.py tests/test_cli.py tests/test_api.py -q`
Expected: all PASS, including `test_edit_diary_drops_empty_stored_tags`.

- [ ] **Step 6: Commit**

```bash
git add -A src tests
git commit -m "Route diary writes and conversions through diary_entry (#262)"
```

---

### Task 3: One `LogRequest` conversion for `LogBody` and `FeedbackBody`

**Files:**
- Modify: `src/tvhub/api.py:88-105` (`LogBody`), `:150-157` (`FeedbackBody`), `:351-362` (`recommendation_feedback`)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `diary_entry.clean_tags`.
- Produces: `_LogFields.log_request(self, watched_date: date) -> LogRequest`. `LogBody.to_request()` is removed; its callers use `body.log_request(body.watched_date)`.

- [ ] **Step 1: Write the failing test**

Add to `tests/test_api.py`:

```python
def test_log_and_feedback_bodies_build_the_same_request() -> None:
    fields = {"rating": 3.5, "review": "  ", "liked": True, "rewatch": True, "tags": [" a ", "", "b"]}
    day = date(2026, 12, 20)
    log = api.LogBody(watched_date=day, **fields).log_request(day)
    feedback = api.FeedbackBody(status="seen", **fields).log_request(day)
    assert log == feedback == LogRequest(day, rating=3.5, review=None, liked=True, rewatch=True, tags=("a", "b"))
```

Make sure `from tvhub import api` and `LogRequest`/`date` are imported at the top of the test file. Add any that are missing.

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/test_api.py::test_log_and_feedback_bodies_build_the_same_request -n0 -q`
Expected: FAIL with `AttributeError: 'LogBody' object has no attribute 'log_request'`.

- [ ] **Step 3: Implement**

In `src/tvhub/api.py`, replace `LogBody` and `FeedbackBody` with:

```python
class _LogFields(BaseModel):
    rating: float | None = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: list[str] = []

    def log_request(self, watched_date: date) -> LogRequest:
        return LogRequest(
            watched_date=watched_date,
            rating=self.rating,
            review=(self.review or "").strip() or None,
            liked=self.liked,
            rewatch=self.rewatch,
            tags=diary_entry.clean_tags(self.tags),
        )


class LogBody(_LogFields):
    watched_date: date


class FeedbackBody(_LogFields):
    status: Literal["seen", "not_seen", "dismissed"]
    watched_date: date | None = None
```

In `recommendation_feedback`:

```python
        req = body.log_request(body.watched_date or date.today()) if body.status == "seen" else None
        return hub.recommendation_feedback(item_id, body.status, req)
```

Replace every `.to_request()` call: `rg -n "to_request\(" src tests` → `body.log_request(body.watched_date)`. Add `diary_entry` to api.py's `from . import ...` line. Drop the `LogRequest` import only if nothing else uses it.

- [ ] **Step 4: Check the app contract is unchanged**

Pydantic puts subclass fields after inherited ones, so `watched_date` moves from first to last in the `LogBody` and `FeedbackBody` property order.

Run: `uv run tvhub openapi && cd frontend && npm run gen:api && cd .. && git diff --exit-code frontend/openapi.json frontend/src/lib/api.gen.ts`
Expected: exit 0.

If the diff shows only reordered properties, declare the fields on each subclass in their original order and keep `_LogFields` as a method-only mixin:

```python
class _LogFields:
    rating: float | None
    review: str | None
    liked: bool
    rewatch: bool
    tags: list[str]

    def log_request(self, watched_date: date) -> LogRequest: ...  # body as above


class LogBody(_LogFields, BaseModel):
    watched_date: date
    rating: float | None = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: list[str] = []
```

Do the same for `FeedbackBody`, with `status`, then the optional `watched_date`, then the five fields. Re-run the diff check until it exits 0.

- [ ] **Step 5: Run the tests**

Run: `uv run pytest tests/test_api.py tests/test_recommend_api.py tests/test_get_routes_read_only.py tests/test_cli.py -q`
Expected: all PASS.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/api.py tests/test_api.py
git commit -m "Share one LogRequest conversion between log and feedback bodies (#262, #116)"
```

---

### Task 4: Full verification

- [ ] **Step 1:** `uv run pytest -q`: exit 0 (judge by the exit code).
- [ ] **Step 2:** Run the project's lint/type checks from `.github/workflows/check.yml` (read the file and run each backend step it lists, e.g. `uv run ruff check`). Each must exit 0.
- [ ] **Step 3:** Run `rg -n "insert_diary_entry|update_diary_entry|diary_log_request|request_from_row|syncstate\.edited|to_request\(" src tests`: no output.
- [ ] **Step 4:** Runtime check against a scratch DB, which needs no Letterboxd. Log a film, store `tags = 'a,,b'` on it, run `tvhub diary edit <id> --rating 3`, then show the entry. Tags read `a, b`.
