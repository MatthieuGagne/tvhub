# Letterboxd sync: one owner (#208)

Closes #208 and #204. Lands before #175.

## Problem

The six-state sync machine (`pending`, `syncing`, `synced`, `failed`, `dirty`, `deleted`) lives as SQL fragments in 15 `library.py` functions, with race handling in `lbsync.py` control flow. HTTP and CLI build the sync differently: HTTP goes through `Hub` (config gate, reduced result); the CLI builds `LetterboxdSync` itself and re-derives the sandbox rule. Only 5 HTTP routes trigger a sync after a diary write; diary PATCH/DELETE and every CLI write do not.

## Modules

### `syncstate.py` — state owner

- `SyncState` `StrEnum` of the six states; `db.py` builds the `lb_sync_state` CHECK from it (identical SQL, no migration).
- Owns every query reading or writing `lb_sync_state`, `lb_claimed_at`, `lb_synced_at`, `lb_error`, `lb_entry_id`, and the sync-row select.
- Owns `CLAIM_TIMEOUT` (10 min) and derives the stale cut-off from `now`; callers never pass `stale_before`.
- Interface:
  - Queues: `pending(conn)`, `changes(conn)`, `missing_ids(conn)`, `counts(conn)`.
  - Claims: `claim_post(conn, id, now) -> Row | None`, `claim_change(conn, id, now) -> Row | None` (claim + reload; `None` = lost race), `release(conn, id)`, `release_stale(conn, now) -> int`.
  - Outcomes: `posted(conn, id, now, lb_entry_id)`, `failed(conn, id, error)`, `edit_applied(conn, row, now) -> bool` (`False` = edited again meanwhile; syncstate itself leaves the entry for the next run), `purged(conn, id)`, `set_entry_id(conn, id, lb_entry_id) -> bool`.
  - User-write transitions: `edited(conn, id)` (`synced`/`syncing` → `dirty`), `deleted(conn, id)` (→ `deleted`).
- Lost races and illegal transitions are return values, never exceptions.
- `library.py` keeps `insert_diary_entry`, `update_diary_entry`, `delete_diary_entry`, which call the user-write transitions instead of embedding state SQL.

### `sync.py` — sync owner

- `Sync(target, letterboxd, now, *, enabled, sandbox)`, built only by `wiring.sync(config, *, sandbox)`.
- `status() -> dict`: `{"enabled", "counts"}`; works on the Sandbox.
- `run(*, dry_run=False) -> SyncReport`: raises `SyncDisabled` when disabled, `SandboxNotSynced` on the Sandbox (dry-run included).
- `backfill_ids(*, dry_run=False) -> BackfillReport`: same gates as `run`.
- `diary_changed() -> None`: runs `run()` quietly; no-op when disabled or Sandbox; logs `LbdError` (including `LbdMissing`) as a warning.
- The sandbox rule exists only here: `wiring.hub`'s `and not sandbox` and `cli/letterboxd.py::_sync_for` are deleted.

### `lbsync.py` — Letterboxd only

`LetterboxdSync` is removed. What remains (`LetterboxdWriter`) posts, edits, deletes, scrapes the diary for entry ids, and resolves slugs. The `lbd` runner stays injected.

## Trigger and data flow

- `Hub` holds a `Sync` (replacing `lb_sync`) and an injected `defer: Callable[[Callable[[], None]], None]`.
- `Hub.log`, `log_film`, `answer_seen` (seen and abandoned), `update_diary`/`edit_diary`, `delete_diary` call `defer(sync.diary_changed)` after the write commits.
- API: `defer` schedules onto the request's `BackgroundTasks`; the 5 ad-hoc `background.add_task(hub.sync_letterboxd_quietly)` calls are removed. Diary PATCH/DELETE now sync too.
- CLI: `defer` runs inline before exit, quietly — a sync failure never fails the write.
- `Hub.startup` keeps syncing pending entries through `sync.diary_changed()`.
- Removed: `Hub.sync_letterboxd`'s reduced result, `Hub.sync_letterboxd_quietly`, `Hub.lb_sync`, `letterboxd_status`'s direct `library.sync_counts`.

## HTTP and CLI surface

- `POST /api/letterboxd/sync` returns the full `SyncReport` (`synced`, `updated`, `deleted`, `failed`, `planned`) — closes #204. Error mapping unchanged: `SyncDisabled` 409, `LbdMissing` 503, `LbdError` 502.
- `GET /api/letterboxd/status` returns `sync.status()`.
- Dry-run and `backfill-ids` stay CLI-only. `cli/letterboxd.py` calls `wiring.sync(config, sandbox=args.sandbox)` directly (no per-command helper). `letterboxd status` keeps working on the Sandbox; `sync` and `backfill-ids` keep refusing it.

## Behaviour preserved

- A claim lost to a concurrent run skips the entry.
- Stale `syncing` claims older than `CLAIM_TIMEOUT` return to `pending` (not on dry-run).
- An entry edited while its post or edit is in flight stays queued for the next run and is not reported as failed.
- `LbdMissing` releases the claim and aborts the run.

## Tests

- New `tests/test_syncstate.py`: one test per transition, including lost-race claims (post and change) and stale-claim release; absorbs the state assertions from `tests/test_library.py`.
- `tests/test_lbsync.py` scenarios retarget to `Sync` unchanged in intent.
- `tests/test_wiring.py`: Sandbox `Sync.run` raises `SandboxNotSynced`; `status` works.
- `tests/test_cli_manage.py`: sandbox cases unchanged; new: `diary add` syncs inline when enabled, stays quiet on the Sandbox.
- `tests/test_api.py`: diary PATCH/DELETE trigger a sync; sync endpoint returns the full report.
- Runtime: one CLI `diary add` and one API sync against the real config, confirmed through `letterboxd status` counts.
