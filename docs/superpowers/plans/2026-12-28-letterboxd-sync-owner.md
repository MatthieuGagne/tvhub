# Letterboxd Sync Owner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give Letterboxd sync one state owner (`syncstate.py`) and one sync owner (`Sync` via `wiring.sync`), with a single diary-changed trigger in `Hub` writes and the full report over HTTP (#208, #204).

**Architecture:** `syncstate.py` owns the six states, queues, claims and transitions. `sync.py` owns the config/sandbox gates, full report, dry-run, backfill and the quiet `diary_changed()` run. `lbsync.py` becomes `LetterboxdWriter` only. `Hub` holds a `Sync`, schedules `diary_changed()` after every diary write through an injected `defer` (inline for CLI, FastAPI background for HTTP).

**Tech Stack:** Python 3.12, sqlite3, FastAPI BackgroundTasks, pytest.

**Spec:** `docs/superpowers/specs/2026-12-28-letterboxd-sync-owner-design.md`

## Global Constraints

- No aliases or shims: move the functions, update every caller, delete the old names.
- Sandbox rule lives only in `Sync`: `run` and `backfill_ids` raise `SandboxNotSynced` (dry-run included); `status` works on the Sandbox; `diary_changed` is a no-op on the Sandbox.
- Config gate lives only in `Sync`: `run`/`backfill_ids` raise `SyncDisabled` when disabled; `diary_changed` is a no-op when disabled.
- CLI calls `wiring.sync(config, sandbox=args.sandbox)` directly (CLAUDE.md: no per-command `_target` helper).
- `db.py` schema SQL text must stay byte-identical (CHECK built from `SyncState`).

---

### Task 1: `syncstate.py` — state owner

**Files:**
- Create: `src/tvhub/syncstate.py`
- Modify: `src/tvhub/db.py:58-61`
- Modify: `src/tvhub/library.py:717-870`
- Modify: `src/tvhub/lbsync.py:17,157-...` (calls to moved functions)
- Modify: `src/tvhub/core.py:660-663`
- Modify: `tests/test_library.py:242,251`
- Modify: `tests/test_watch.py:93`
- Modify: `tests/test_lbsync.py:150-160,182,216-227,332,420,454`
- Test: `tests/test_syncstate.py`

**Interfaces:**
- Produces: `syncstate.SyncState`, `syncstate.CLAIM_TIMEOUT`, `syncstate.EDITABLE_COLUMNS`, `syncstate.current_state(conn, id) -> str`, `syncstate.pending(conn)`, `syncstate.changes(conn)`, `syncstate.missing_ids(conn)`, `syncstate.counts(conn)`, `syncstate.entry(conn, id) -> Row | None`, `syncstate.set_entry_id(conn, id, lb_entry_id) -> bool`, `syncstate.claim_post(conn, id, now) -> Row | None`, `syncstate.claim_change(conn, id, now) -> Row | None`, `syncstate.release(conn, id)`, `syncstate.release_stale(conn, now) -> int`, `syncstate.posted(conn, id, now, lb_entry_id=None)`, `syncstate.failed(conn, id, error)`, `syncstate.edit_applied(conn, row, now) -> bool`, `syncstate.purged(conn, id)`, `syncstate.edited(conn, id)`, `syncstate.deleted(conn, id) -> bool`.
- Consumes: nothing from other tasks.

- [ ] **Step 1: Write `tests/test_syncstate.py`**

```python
from datetime import date

import pytest

from tvhub import db, identity, library, syncstate
from tvhub.models import LogRequest

NOW = "2026-12-21T13:00:00+00:00"
LATER = "2026-12-21T13:20:00+00:00"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    try:
        with c:
            fid = identity.find_or_create(c, title="Alien", year=1979, letterboxd_slug="alien")
            library.add_diary_entry(c, fid, LogRequest(date(2026, 12, 1)), origin="app")
        yield c
    finally:
        c.close()


def row(conn, entry_id=1):
    return conn.execute("SELECT * FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()


def test_claim_post_marks_syncing_and_second_claim_is_lost(conn) -> None:
    claimed = syncstate.claim_post(conn, 1, NOW)
    assert claimed["lb_sync_state"] == "syncing"
    assert syncstate.claim_post(conn, 1, NOW) is None


def test_failed_post_can_be_reclaimed(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    syncstate.failed(conn, 1, "boom")
    r = row(conn)
    assert (r["lb_sync_state"], r["lb_error"], r["lb_claimed_at"]) == ("failed", "boom", None)
    assert syncstate.claim_post(conn, 1, NOW) is not None


def test_stale_claim_is_released(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    assert syncstate.release_stale(conn, NOW) == 0
    assert syncstate.release_stale(conn, LATER) == 1
    assert row(conn)["lb_sync_state"] == "pending"


def test_release_marks_pending(conn) -> None:
    syncstate.claim_post(conn, 1, NOW)
    syncstate.release(conn, 1)
    assert row(conn)["lb_sync_state"] == "pending"


def test_edit_marks_dirty_and_stale_apply_keeps_it_dirty(conn) -> None:
    syncstate.posted(conn, 1, NOW, "https://boxd.it/abc")
    syncstate.edited(conn, 1)
    claimed = syncstate.claim_change(conn, 1, NOW)
    assert claimed is not None
    assert syncstate.edit_applied(conn, claimed, NOW) is True
    assert syncstate.current_state(conn, 1) == "synced"
    syncstate.edited(conn, 1)
    stale = syncstate.entry(conn, 1)
    library.update_diary_entry(conn, 1, LogRequest(date(2026, 12, 2)))
    assert syncstate.edit_applied(conn, stale, NOW) is False
    assert syncstate.current_state(conn, 1) == "dirty"


def test_claim_change_lost_to_fresh_claim(conn) -> None:
    syncstate.posted(conn, 1, NOW, "x")
    syncstate.edited(conn, 1)
    assert syncstate.claim_change(conn, 1, NOW) is not None
    assert syncstate.claim_change(conn, 1, NOW) is None


def test_delete_marks_deleted_once(conn) -> None:
    assert syncstate.deleted(conn, 1) is True
    assert syncstate.deleted(conn, 1) is False
```

- [ ] **Step 2: Run the new test to confirm it fails**

Run: `pytest tests/test_syncstate.py -q`
Expected: `ModuleNotFoundError: No module named 'tvhub.syncstate'`.

- [ ] **Step 3: Create `src/tvhub/syncstate.py`**

```python
"""The Letterboxd sync state machine: states, transitions, claims and queues (#208)."""

import sqlite3
from datetime import datetime, timedelta
from enum import StrEnum

CLAIM_TIMEOUT = timedelta(minutes=10)


class SyncState(StrEnum):
    PENDING = "pending"
    SYNCING = "syncing"
    SYNCED = "synced"
    FAILED = "failed"
    DIRTY = "dirty"
    DELETED = "deleted"


EDITABLE_COLUMNS = ("watched_date", "rating", "liked", "rewatch", "review_text", "tags")
_SYNC_ROW_SELECT = (
    "SELECT d.*, f.letterboxd_slug, f.tmdb_id, f.title "
    "FROM diary_entry d JOIN film f ON f.id = d.film_id"
)


def stale_before(now: str) -> str:
    return (datetime.fromisoformat(now) - CLAIM_TIMEOUT).isoformat()


def current_state(conn: sqlite3.Connection, entry_id: int) -> str:
    return conn.execute("SELECT lb_sync_state FROM diary_entry WHERE id = ?", (entry_id,)).fetchone()[0]


def pending(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('pending', 'failed') ORDER BY d.id"
    ).fetchall()


def changes(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        f"{_SYNC_ROW_SELECT} WHERE d.lb_sync_state IN ('dirty', 'deleted') ORDER BY d.id"
    ).fetchall()


def missing_ids(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT d.*, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.lb_sync_state IN ('synced', 'dirty', 'deleted') AND d.lb_synced_at IS NOT NULL
             AND (d.lb_entry_id IS NULL OR TRIM(d.lb_entry_id) = '')"""
    ).fetchall()


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    rows = conn.execute("SELECT lb_sync_state, COUNT(*) AS n FROM diary_entry GROUP BY lb_sync_state").fetchall()
    result = {state.value: 0 for state in SyncState}
    result.update({r["lb_sync_state"]: r["n"] for r in rows})
    return result


def entry(conn: sqlite3.Connection, entry_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SYNC_ROW_SELECT} WHERE d.id = ?", (entry_id,)).fetchone()


def set_entry_id(conn: sqlite3.Connection, entry_id: int, lb_entry_id: str) -> bool:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_entry_id = ?
           WHERE id = ? AND lb_sync_state IN ('synced', 'dirty', 'deleted')
             AND (lb_entry_id IS NULL OR TRIM(lb_entry_id) = '')""",
        (lb_entry_id, entry_id),
    )
    return cur.rowcount == 1


def claim_post(conn: sqlite3.Connection, entry_id: int, now: str) -> sqlite3.Row | None:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'syncing', lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('pending', 'failed')""",
        (now, entry_id),
    )
    return entry(conn, entry_id) if cur.rowcount == 1 else None


def claim_change(conn: sqlite3.Connection, entry_id: int, now: str) -> sqlite3.Row | None:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_claimed_at = ?
           WHERE id = ? AND lb_sync_state IN ('dirty', 'deleted')
             AND (lb_claimed_at IS NULL OR lb_claimed_at < ?)""",
        (now, entry_id, stale_before(now)),
    )
    return entry(conn, entry_id) if cur.rowcount == 1 else None


def release(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL "
        "WHERE id = ? AND lb_sync_state = 'syncing'",
        (entry_id,),
    )


def release_stale(conn: sqlite3.Connection, now: str) -> int:
    cur = conn.execute(
        """UPDATE diary_entry SET lb_sync_state = 'pending', lb_claimed_at = NULL
           WHERE lb_sync_state = 'syncing' AND lb_claimed_at < ?""",
        (stale_before(now),),
    )
    return cur.rowcount


def posted(conn: sqlite3.Connection, entry_id: int, now: str, lb_entry_id: str | None = None) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'synced'
             WHEN 'pending' THEN 'synced' WHEN 'failed' THEN 'synced' ELSE lb_sync_state END,
             lb_synced_at = ?, lb_entry_id = COALESCE(?, lb_entry_id), lb_error = NULL, lb_claimed_at = NULL
           WHERE id = ?""",
        (now, lb_entry_id, entry_id),
    )


def failed(conn: sqlite3.Connection, entry_id: int, error: str | None) -> None:
    conn.execute(
        """UPDATE diary_entry SET lb_sync_state = CASE lb_sync_state WHEN 'syncing' THEN 'failed' ELSE lb_sync_state END,
             lb_error = ?, lb_claimed_at = NULL WHERE id = ?""",
        (error, entry_id),
    )


def edit_applied(conn: sqlite3.Connection, row: sqlite3.Row, now: str) -> bool:
    unchanged = " AND ".join(f"{col} IS ?" for col in EDITABLE_COLUMNS)
    cur = conn.execute(
        f"""UPDATE diary_entry SET lb_sync_state = 'synced', lb_synced_at = ?, lb_error = NULL, lb_claimed_at = NULL
            WHERE id = ? AND lb_sync_state = 'dirty' AND {unchanged}""",
        (now, row["id"], *(row[col] for col in EDITABLE_COLUMNS)),
    )
    if cur.rowcount == 1:
        return True
    failed(conn, row["id"], None)  # edited again meanwhile: next run sends it
    return False


def purged(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute("UPDATE play_session SET diary_entry_id = NULL WHERE diary_entry_id = ?", (entry_id,))
    conn.execute("DELETE FROM diary_entry WHERE id = ? AND lb_sync_state = 'deleted'", (entry_id,))


def edited(conn: sqlite3.Connection, entry_id: int) -> None:
    conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'dirty' "
        "WHERE id = ? AND lb_sync_state IN ('synced', 'syncing')",
        (entry_id,),
    )


def deleted(conn: sqlite3.Connection, entry_id: int) -> bool:
    cur = conn.execute(
        "UPDATE diary_entry SET lb_sync_state = 'deleted' WHERE id = ? AND lb_sync_state != 'deleted'",
        (entry_id,),
    )
    return cur.rowcount == 1
```

- [ ] **Step 4: Point `db.py` CHECK at `SyncState`**

At `src/tvhub/db.py`:
1. Add `from .syncstate import SyncState` and, before `SCHEMA`, `_SYNC_STATES_SQL = ", ".join(f"'{s.value}'" for s in SyncState)`.
2. Change `SCHEMA = """` to `SCHEMA = f"""` and replace the diary_entry check line with `CHECK (lb_sync_state IN ({_SYNC_STATES_SQL})),`.
The expanded string must equal the current schema text: `'pending', 'syncing', 'synced', 'failed', 'dirty', 'deleted'`.

- [ ] **Step 5: Move state operations out of `library.py`**

- Delete from `library.py`: `mark_synced`, `_SYNC_ROW_SELECT`, `sync_queue`, `change_queue`, `missing_entry_ids`, `set_entry_id`, `claim_change`, `_EDITABLE_COLUMNS`, `mark_edit_synced`, `purge_diary_entry`, `sync_entry`, `claim_diary_entry`, `release_claim`, `release_stale_claims`, `mark_sync_failed`, `sync_counts`.
- Add `from . import syncstate` at the top.
- `log_result`: `state = syncstate.current_state(conn, entry_id)`.
- `update_diary_entry`:

```python
def update_diary_entry(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool:
    cur = conn.execute(
        f"""UPDATE diary_entry SET {", ".join(f"{col} = ?" for col in syncstate.EDITABLE_COLUMNS)}
           WHERE id = ? AND lb_sync_state != 'deleted'""",
        (req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch), req.review,
         ",".join(req.tags) or None, entry_id),
    )
    if cur.rowcount != 1:
        return False
    syncstate.edited(conn, entry_id)
    return True
```

- `delete_diary_entry`: `return syncstate.deleted(conn, entry_id)`.

- [ ] **Step 6: Update callers of the moved functions**

In `src/tvhub/lbsync.py`:
- Delete `CLAIM_TIMEOUT` and the `timedelta`/`datetime` imports used only for it; `from . import syncstate`.
- `status`: `syncstate.counts(conn)`.
- `backfill_entry_ids`: `syncstate.missing_ids(conn)`, `syncstate.set_entry_id(...)`.
- `run`: compute `stale_before = syncstate.stale_before(self.now())` if still needed by the call, but pass only `now`:
  - `syncstate.release_stale(conn, self.now())`
  - `syncstate.pending(conn)`
  - `claimed = syncstate.claim_post(conn, row["id"], self.now())`; if `None`, log and continue (no separate `sync_entry`).
  - `syncstate.release(conn, row["id"])`
  - `syncstate.failed(conn, row["id"], str(e))`
  - `syncstate.posted(conn, row["id"], self.now(), lb_entry_id)`
- `_apply_changes`: remove the `stale_before` parameter; `changes = syncstate.changes(conn)`; `row = syncstate.claim_change(conn, entry_id, self.now())`; if `None`, log and continue; `syncstate.failed(conn, entry_id, None)` on `LbdMissing`.
- `_apply_change`: `syncstate.purged(conn, row["id"])`; replace `mark_edit_synced` + fallback `mark_sync_failed` with:

```python
with self.connect() as conn:
    if not syncstate.edit_applied(conn, row, self.now()):
        return None
```

In `src/tvhub/core.py`: `letterboxd_status` uses `syncstate.counts(conn)` (import `syncstate`); in Task 2 it becomes `self.sync.status()`.

Update tests mechanically:
- `tests/test_library.py`: import `syncstate`; `library.mark_synced(conn, e2, NOW)` → `syncstate.posted(conn, e2, NOW)`; `library.mark_synced(conn, latest, NOW, lb_entry_id="abc")` → `syncstate.posted(conn, latest, NOW, "abc")`.
- `tests/test_watch.py`: same replacement for line 93.
- `tests/test_lbsync.py`: import `syncstate`; replace:
  - `library.claim_diary_entry(conn, X, T)` used as a truthy statement → `syncstate.claim_post(conn, X, T) is not None`
  - `library.sync_queue(conn)` → `syncstate.pending(conn)`
  - `library.mark_synced(conn, X, T, Y)` → `syncstate.posted(conn, X, T, Y)`

- [ ] **Step 7: Run the affected tests**

Run: `pytest tests/test_syncstate.py tests/test_library.py tests/test_watch.py tests/test_lbsync.py tests/test_core.py::test_startup_does_not_raise_when_pending_post_fails -q`
Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/syncstate.py src/tvhub/db.py src/tvhub/library.py src/tvhub/lbsync.py src/tvhub/core.py tests/test_syncstate.py tests/test_library.py tests/test_watch.py tests/test_lbsync.py
git commit -m "refactor: move Letterboxd sync state machine into syncstate (#208)"
```

---

### Task 2: `Sync` owner, `LetterboxdWriter`, `wiring.sync`

**Files:**
- Create: `src/tvhub/sync.py`
- Modify: `src/tvhub/lbsync.py` (replace `LetterboxdSync` with `LetterboxdWriter`; delete `SyncReport`, `BackfillReport`)
- Modify: `src/tvhub/wiring.py` (add `sync`; `hub` passes `sync`, drops `and not sandbox`)
- Modify: `src/tvhub/core.py` (`HubSettings`, `Hub.__init__` takes `sync: Sync`; drop `lb_sync`; `sync_letterboxd` full report; remove `sync_letterboxd_quietly`; `letterboxd_status` -> `self.sync.status()`; `startup` -> `self.sync.diary_changed()`)
- Modify: `src/tvhub/cli/letterboxd.py`
- Modify: `tests/hubs.py`
- Modify: `tests/test_wiring.py`
- Modify: `tests/test_lbsync.py`
- Modify: `tests/test_core.py:717-723`

**Interfaces:**
- Consumes: `syncstate` from Task 1.
- Produces: `Sync(connect, letterboxd, now, *, enabled: bool, sandbox: bool)`, `Sync.status() -> dict`, `Sync.run(*, dry_run=False) -> SyncReport`, `Sync.backfill_ids(*, dry_run=False) -> BackfillReport`, `Sync.diary_changed() -> None`, `wiring.sync(config, *, sandbox) -> Sync`, `LetterboxdWriter.post/edit/delete/diary_entries`, `Hub.sync`.

- [ ] **Step 1: Write one failing test for the sandbox owner**

In `tests/test_wiring.py`, replace `test_hub_on_the_sandbox_never_syncs_letterboxd`:

```python
def test_sandbox_sync_refuses_writes_but_reports_status(tmp_path: Path) -> None:
    from tvhub.errors import SandboxNotSynced

    config = Config(db_path=tmp_path / "tvhub.db", letterboxd_sync=True)
    live = wiring.hub(config, sandbox=False)
    sandbox = wiring.hub(config, sandbox=True)
    assert live.sync.enabled and not live.sync.sandbox
    assert sandbox.sync.sandbox
    assert sandbox.sync.status()["enabled"] is False
    with pytest.raises(SandboxNotSynced):
        sandbox.sync.run()
    with pytest.raises(SandboxNotSynced):
        sandbox.sync.backfill_ids()
```

Run: `pytest tests/test_wiring.py::test_sandbox_sync_refuses_writes_but_reports_status -q`
Expected: FAIL with `AttributeError` (`HubSettings`/`Hub` have no `sync`).

- [ ] **Step 2: Create `src/tvhub/sync.py`**

```python
"""The Letterboxd sync owner: config and sandbox gates, full report, dry-run, backfill (#208)."""

import logging
from dataclasses import dataclass, field

from . import syncstate
from .errors import SandboxNotSynced, SyncDisabled
from .letterboxd import LbdError, LbdMissing
from .lbsync import LetterboxdWriter, NotOnLetterboxd, _lid

log = logging.getLogger(__name__)


@dataclass
class SyncReport:
    synced: int = 0
    updated: int = 0
    deleted: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)
    planned: list[int] = field(default_factory=list)


@dataclass
class BackfillReport:
    updated: int = 0
    unmatched: list[int] = field(default_factory=list)
    ambiguous: list[int] = field(default_factory=list)


class Sync:
    def __init__(self, connect, letterboxd, now, *, enabled: bool, sandbox: bool) -> None:
        self.connect = connect
        self.now = now
        self.enabled = enabled
        self.sandbox = sandbox
        self.writer = LetterboxdWriter(connect, letterboxd)

    def _require_sync(self) -> None:
        if not self.enabled:
            raise SyncDisabled("Letterboxd sync is off on this device")
        if self.sandbox:
            raise SandboxNotSynced("the Sandbox is never synced to Letterboxd; run without --sandbox")

    def status(self) -> dict:
        with self.connect() as conn:
            counts = syncstate.counts(conn)
        return {"enabled": self.enabled and not self.sandbox, "counts": counts}

    def backfill_ids(self, *, dry_run: bool = False) -> BackfillReport:
        self._require_sync()
        report = BackfillReport()
        with self.connect() as conn:
            candidates = syncstate.missing_ids(conn)
        if not candidates:
            return report
        candidate_keys = {(row["letterboxd_slug"], row["watched_date"]) for row in candidates}
        diary = self.writer.diary_entries(candidate_keys)
        resolved = {}
        for row in candidates:
            matches = list(diary.get((row["letterboxd_slug"], row["watched_date"]), []))
            if len(matches) > 1 and row["rating"] is not None:
                matches = [entry for entry in matches if entry.rating == row["rating"]]
            if not matches:
                report.unmatched.append(row["id"])
            elif len(matches) > 1:
                report.ambiguous.append(row["id"])
            else:
                resolved[row["id"]] = matches[0]
        by_entry: dict[str, list[int]] = {}
        for entry_id, entry in resolved.items():
            by_entry.setdefault(entry.entry_id, []).append(entry_id)
        for ids in by_entry.values():
            if len(ids) > 1:
                for entry_id in ids:
                    resolved.pop(entry_id)
                    report.ambiguous.append(entry_id)
        for row in candidates:
            entry = resolved.get(row["id"])
            if entry is None:
                continue
            if dry_run:
                report.updated += 1
                continue
            with self.connect() as conn:
                changed = syncstate.set_entry_id(conn, row["id"], entry.entry_id)
            if changed:
                report.updated += 1
        return report

    def run(self, *, dry_run: bool = False) -> SyncReport:
        self._require_sync()
        report = SyncReport()
        with self.connect() as conn:
            if not dry_run:
                syncstate.release_stale(conn, self.now())
            queue = syncstate.pending(conn)
        for row in queue:
            if dry_run:
                report.planned.append(row["id"])
                continue
            with self.connect() as conn:
                claimed = syncstate.claim_post(conn, row["id"], self.now())
            if claimed is None:
                log.info("entry %s: claim lost to another run", row["id"])
                continue
            try:
                lb_entry_id = self.writer.post(claimed)
            except LbdMissing:
                with self.connect() as conn:
                    syncstate.release(conn, row["id"])
                raise
            except (LbdError, NotOnLetterboxd) as e:
                with self.connect() as conn:
                    syncstate.failed(conn, row["id"], str(e))
                report.failed.append((row["id"], str(e)))
                continue
            if lb_entry_id is None:
                log.info("entry %s: lbd output had no entry id", row["id"])
            with self.connect() as conn:
                syncstate.posted(conn, row["id"], self.now(), lb_entry_id)
            report.synced += 1
        self._apply_changes(report, dry_run=dry_run)
        return report

    def _apply_changes(self, report: SyncReport, *, dry_run: bool) -> None:
        with self.connect() as conn:
            changes = syncstate.changes(conn)
        if dry_run:
            report.planned += [row["id"] for row in changes]
            return
        no_id_error = "no Letterboxd entry id"
        if any(row["lb_synced_at"] and _lid(row["lb_entry_id"]) is None for row in changes):
            try:
                self.backfill_ids()
            except LbdMissing:
                raise
            except LbdError as e:  # recorded on each entry still missing its id
                no_id_error = f"no Letterboxd entry id (lookup failed: {e})"
        for queued in changes:
            entry_id = queued["id"]
            with self.connect() as conn:
                row = syncstate.claim_change(conn, entry_id, self.now())
            if row is None:
                log.info("entry %s: claimed by another run", entry_id)
                continue
            try:
                error = self._apply_change(row, report, no_id_error)
            except LbdMissing:
                with self.connect() as conn:
                    syncstate.failed(conn, entry_id, None)
                raise
            except (LbdError, NotOnLetterboxd) as e:
                error = str(e)
            if error is not None:
                with self.connect() as conn:
                    syncstate.failed(conn, entry_id, error)
                report.failed.append((entry_id, error))

    def _apply_change(self, row, report: SyncReport, no_id_error: str) -> str | None:
        reached = row["lb_synced_at"] is not None
        lid = _lid(row["lb_entry_id"])
        if reached and lid is None:
            return no_id_error
        if row["lb_sync_state"] == "deleted":
            if reached:
                self.writer.delete(row, lid)
            with self.connect() as conn:
                syncstate.purged(conn, row["id"])
            report.deleted += 1
            return None
        if not self.writer.edit(row, lid):
            return "entry no longer on Letterboxd"
        with self.connect() as conn:
            if not syncstate.edit_applied(conn, row, self.now()):
                return None
        report.updated += 1
        return None

    def diary_changed(self) -> None:
        if not self.enabled or self.sandbox:
            return
        try:
            report = self.run()
        except LbdError as e:
            log.warning("Letterboxd sync skipped: %s", e)
            return
        if report.synced or report.failed:
            log.info("Letterboxd sync: %d copied, %d failed", report.synced, len(report.failed))
```

- [ ] **Step 3: Shrink `lbsync.py` to `LetterboxdWriter`**

- Delete `class LetterboxdSync`, `SyncReport`, `BackfillReport`, and the `library` / `errors` imports no longer used.
- Keep `NotOnLetterboxd`, `request_from_row`, `_entry_id`, `_lid`, HTML parsing, `DiaryEntry`.
- Add:

```python
class LetterboxdWriter:
    """Talks to Letterboxd: post, edit, delete, and read the diary for entry ids."""

    def __init__(self, connect, letterboxd) -> None:
        self.connect = connect
        self.letterboxd = letterboxd

    def post(self, row) -> str | None:
        output = self.letterboxd.log(self._slug(row), request_from_row(row))
        return _entry_id(output)

    def edit(self, row, lid: str) -> bool:
        return self.letterboxd.edit_entry(lid, self._slug(row), request_from_row(row))

    def delete(self, row, lid: str) -> None:
        self.letterboxd.delete_entry(lid, self._slug(row))

    def diary_entries(self, keys: set[tuple[str | None, str]]) -> dict[tuple[str | None, str], list[DiaryEntry]]:
        diary: dict[tuple[str | None, str], list[DiaryEntry]] = {}
        username = self.letterboxd.username()
        path: str | None = f"/{username}/films/diary/"
        visited: set[str] = set()
        while path and path not in visited and not keys <= diary.keys():
            visited.add(path)
            page = self.letterboxd.web_get(path)
            for entry in parse_diary_html(page):
                diary.setdefault((entry.slug, entry.watched_date), []).append(entry)
            path = next_diary_page(page)
        return diary

    def _slug(self, row) -> str:
        if row["letterboxd_slug"]:
            return row["letterboxd_slug"]
        if row["tmdb_id"] is None:
            raise NotOnLetterboxd("film not on Letterboxd (no TMDB id)")
        try:
            slug = self.letterboxd.slug_for_tmdb(row["tmdb_id"])
        except LbdNotFound as e:
            raise NotOnLetterboxd("film not on Letterboxd") from e
        with self.connect() as conn:
            conflicts = identity.attach(conn, row["film_id"], letterboxd_slug=slug)
        if conflicts:
            raise NotOnLetterboxd(f"Letterboxd film {slug} is already linked to another tvhub film")
        return slug
```

- [ ] **Step 4: Wire `wiring.sync` and inject into `Hub`**

`src/tvhub/wiring.py`:

```python
from .core import Hub, HubSettings, Providers, utcnow
from .sync import Sync

def sync(config: Config, *, sandbox: bool) -> Sync:
    target = database(config, sandbox=sandbox)
    return Sync(target.connect, letterboxd(config), utcnow, enabled=config.letterboxd_sync, sandbox=sandbox)

def hub(config: Config, *, sandbox: bool) -> Hub:
    settings = HubSettings(recommend=config.recommend, roku_mode=config.roku_mode)
    return Hub(
        database(config, sandbox=sandbox), providers(config), settings,
        sync=sync(config, sandbox=sandbox),
    )
```

`src/tvhub/core.py`:
- Remove `letterboxd_sync` from `HubSettings`.
- Import `Sync` from `.sync`; remove `LetterboxdSync` import and `syncstate` import.
- `Hub.__init__` signature adds keyword-only `sync: Sync` (keep `now`, `sleep`); set `self.sync = sync`; delete `self.lb_sync`.
- `startup`: `self.sync.diary_changed()`.
- `sync_letterboxd`:

```python
    def sync_letterboxd(self) -> dict:
        report = self.sync.run()
        return {
            "synced": report.synced,
            "updated": report.updated,
            "deleted": report.deleted,
            "failed": [{"id": i, "error": e} for i, e in report.failed],
            "planned": report.planned,
        }
```

- Delete `sync_letterboxd_quietly`; `letterboxd_status` returns `self.sync.status()`.

- [ ] **Step 5: Point the CLI at `wiring.sync`**

`src/tvhub/cli/letterboxd.py`:
- Delete `_sync_for`, `SandboxNotSynced`, `LetterboxdSync`, `utcnow` imports.
- `_sync`: `sync = wiring.sync(config, sandbox=args.sandbox)`.
- `_status`: `for state, count in sync.status()["counts"].items():`.
- `_backfill_ids`: `report = sync.backfill_ids(dry_run=args.dry_run)`.

- [ ] **Step 6: Update test construction**

- `tests/hubs.py`: build `target = Database(path)` and

```python
    sync = Sync(target.connect, letterboxd if letterboxd is not None else Letterboxd(no_lbd),
                now, enabled=letterboxd_sync, sandbox=target.sandbox)
    settings = HubSettings(services=services, recommend=recommend, roku_mode=roku_mode)
    return Hub(target, providers, settings, now=now, sleep=sleep, sync=sync)
```

- `tests/test_lbsync.py`:
  - `from tvhub.lbsync import _entry_id, parse_diary_html`
  - `from tvhub.sync import Sync`
  - Replace `LetterboxdSync(connect, lb, lambda: NOW)` with `Sync(connect, lb, lambda: NOW, enabled=True, sandbox=False)` in all 6 sites.
- `tests/test_core.py`: update expected dicts:

```python
    assert hub.sync_letterboxd() == {"synced": 1, "updated": 0, "deleted": 0, "failed": [], "planned": []}
    assert hub.sync_letterboxd() == {"synced": 0, "updated": 0, "deleted": 0, "failed": [], "planned": []}
```

- [ ] **Step 7: Run the sync-related suites**

Run: `pytest tests/test_syncstate.py tests/test_lbsync.py tests/test_wiring.py tests/test_core.py tests/test_cli_manage.py -q`
Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/sync.py src/tvhub/lbsync.py src/tvhub/wiring.py src/tvhub/core.py src/tvhub/cli/letterboxd.py tests/hubs.py tests/test_wiring.py tests/test_lbsync.py tests/test_core.py
git commit -m "refactor: add Sync owner over syncstate and wire it through wiring (#208)"
```

---

### Task 3: diary-changed trigger via `Hub.defer`, full HTTP report

**Files:**
- Modify: `src/tvhub/core.py` (defer injection, triggers in write methods, `answer_seen`, `recommendation_feedback`)
- Modify: `src/tvhub/api.py` (app-level defer dependency; remove 5 ad-hoc `background.add_task` calls)
- Modify: `tests/test_api.py` (new PATCH/DELETE trigger test, full-report endpoint test)
- Modify: `tests/test_core.py` (inline trigger test)
- Modify: `tests/test_cli_manage.py` (new CLI inline-sync and sandbox-quiet tests)

**Interfaces:**
- Consumes: `Hub.sync`, `Sync.diary_changed` from Task 2.
- Produces: `Hub.defer_to(defer)` context manager; `defer` constructor keyword (default inline); app dependency wiring `BackgroundTasks.add_task`.

- [ ] **Step 1: Write failing tests**

`tests/test_api.py` (after `test_edit_and_delete_diary_entry`):

```python
def test_diary_patch_and_delete_trigger_background_sync(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        if args[0] == "log":
            return '{"logEntry": {"id": "lb-1"}}'
        return runner(args)

    client = make_sync_client(tmp_path, run, letterboxd_sync=True)
    log_a_session(client)
    entry = client.get("/api/diary").json()["items"][0]
    assert entry["lb_sync_state"] == "synced"
    calls.clear()
    r = client.patch(
        f"/api/diary/{entry['id']}",
        json={"watched_date": "2026-12-17", "rating": 5.0, "review": "Edited", "liked": True,
              "rewatch": False, "tags": []},
    )
    assert r.status_code == 200
    assert any(args[0] == "edit" for args in calls)
    assert client.get("/api/diary").json()["items"][0]["lb_sync_state"] == "synced"
    r = client.delete(f"/api/diary/{entry['id']}")
    assert r.status_code == 200
    assert any(args[0] == "delete" for args in calls)
    assert client.get("/api/diary").json()["items"] == []


def test_sync_endpoint_returns_full_report(tmp_path: Path) -> None:
    client = make_sync_client(tmp_path, runner, letterboxd_sync=True)
    r = client.post("/api/letterboxd/sync")
    assert r.status_code == 200
    assert r.json() == {"synced": 0, "updated": 0, "deleted": 0, "failed": [], "planned": []}
```

`tests/test_core.py`:

```python
def test_log_film_triggers_sync_inline_by_default(env) -> None:
    hub, _, _, _ = env
    hub.startup()
    hub.log_film(film_id(hub), LogRequest(date(2026, 12, 18)))
    assert hub.letterboxd_status()["counts"]["synced"] == 1
```

`tests/test_cli_manage.py` (add `from tvhub import wiring` and `from tvhub.letterboxd import Letterboxd` imports):

```python
def test_diary_add_syncs_inline_when_enabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[list[str]] = []

    def run(args: list[str]) -> str:
        called.append(args)
        if args[0] == "log":
            return '{"logEntry": {"id": "lb-1"}}'
        return ""

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(wiring, "letterboxd", lambda config: Letterboxd(run))
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\n[letterboxd]\nsync = true\n', encoding="utf-8"
    )
    conn = db.connect(tmp_path / "t.db")
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
    conn.close()
    main(["--config", str(config), "diary", "add", str(heat)])
    assert any(args[0] == "log" for args in called)
    conn = db.connect(tmp_path / "t.db")
    state = conn.execute("SELECT lb_sync_state FROM diary_entry").fetchone()[0]
    conn.close()
    assert state == "synced"


def test_diary_add_on_sandbox_stays_quiet_with_sync_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    config = tmp_path / "config.toml"
    config.write_text(
        f'db_path = "{(tmp_path / "t.db").as_posix()}"\nlbd = "lbd-must-not-run"\n[letterboxd]\nsync = true\n',
        encoding="utf-8",
    )
    conn = db.connect(tmp_path / "t.sandbox.db")
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995)
    conn.close()
    main(["--config", str(config), "--sandbox", "diary", "add", str(heat)])
    captured = capsys.readouterr()
    assert "pending" in captured.out
    assert "lbd-must-not-run" not in captured.err
```

Run: `pytest tests/test_api.py::test_diary_patch_and_delete_trigger_background_sync tests/test_api.py::test_sync_endpoint_returns_full_report tests/test_core.py::test_log_film_triggers_sync_inline_by_default tests/test_cli_manage.py::test_diary_add_syncs_inline_when_enabled tests/test_cli_manage.py::test_diary_add_on_sandbox_stays_quiet_with_sync_enabled -q`
Expected: trigger tests fail (no sync call yet); full-report passes or fails on shape.

- [ ] **Step 2: Add defer support to `Hub`**

In `src/tvhub/core.py` add:

```python
from contextlib import contextmanager
from contextvars import ContextVar

_request_defer: ContextVar[Callable[[Callable[[], None]], None] | None] = ContextVar(
    "tvhub_request_defer", default=None
)
```

In `Hub.__init__`, add keyword-only `defer: Callable[[Callable[[], None]], None] = lambda task: task()` and store `self._defer = defer`. Add methods:

```python
    @contextmanager
    def defer_to(self, defer: Callable[[Callable[[], None]], None]):
        token = _request_defer.set(defer)
        try:
            yield
        finally:
            _request_defer.reset(token)

    def _diary_changed(self) -> None:
        task = self.sync.diary_changed
        (_request_defer.get() or self._defer)(task)
```

- [ ] **Step 3: Call `_diary_changed()` from every diary write**

In `Hub`, call `self._diary_changed()` after the DB transaction in:
- `log`: compute `result = library.log_result(conn, entry_id)` inside the `with`, call `self._diary_changed()`, return `result`.
- `log_film`: same pattern.
- `answer_seen`: restructure so the `with self._db()` block stores `result`, then call `self._diary_changed()` only when `diary_entry_id is not None`, then return `result`.
- `update_diary`: return the row after calling `self._diary_changed()` when the update succeeded.
- `edit_diary`: same.
- `delete_diary`: call after successful delete.
- `recommendation_feedback`: after `self.recommender.feedback(...)`, call `self._diary_changed()` when `status == "seen"`.

Remove the ad-hoc triggers from `api.py` (`background.add_task(hub.sync_letterboxd_quietly)` in 5 routes); that also removes the sync-only `background: BackgroundTasks` parameters from `log_session`, `log_film`, `add_to_playlist`, `remove_from_playlist`, `recommendation_feedback`.

- [ ] **Step 4: Schedule deferred syncs on FastAPI `BackgroundTasks`**

In `src/tvhub/api.py`, import `Depends` and inside `create_app` before constructing `app`:

```python
    def request_defer(background: BackgroundTasks):
        with hub.defer_to(background.add_task):
            yield

    app = FastAPI(title="tvhub", dependencies=[Depends(request_defer)])
```

- [ ] **Step 5: Run the affected suites**

Run: `pytest tests/test_api.py tests/test_core.py tests/test_recommend_api.py tests/test_no_letterboxd.py tests/test_wiring.py tests/test_cli_manage.py -q`
Expected: all pass, including the existing background-sync tests.

- [ ] **Step 6: Full verification**

Run: `pytest -q`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py tests/test_api.py tests/test_core.py
git commit -m "feat: raise Letterboxd sync from diary writes and return the full report (#208, #204)"
```
