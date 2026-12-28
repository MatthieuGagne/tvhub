"""The Letterboxd sync owner: config and sandbox gates, full report, dry-run, backfill (#208)."""

import logging
from dataclasses import dataclass, field

from . import syncstate
from .errors import SandboxNotSynced, SyncDisabled
from .letterboxd import LbdError, LbdMissing
from .lbsync import LetterboxdWriter, NotOnLetterboxd, entry_lid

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

    @property
    def available(self) -> bool:
        return self.enabled and not self.sandbox

    def _require_sync(self) -> None:
        if self.sandbox:
            raise SandboxNotSynced("the Sandbox is never synced to Letterboxd; run without --sandbox")
        if not self.enabled:
            raise SyncDisabled("Letterboxd sync is off on this device")

    def status(self) -> dict:
        with self.connect() as conn:
            counts = syncstate.counts(conn)
        return {"enabled": self.available, "counts": counts}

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
        if any(row["lb_synced_at"] and entry_lid(row["lb_entry_id"]) is None for row in changes):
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
        lid = entry_lid(row["lb_entry_id"])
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
        if not self.available:
            return
        try:
            report = self.run()
        except LbdError as e:
            log.warning("Letterboxd sync skipped: %s", e)
            return
        if report.synced or report.failed:
            log.info("Letterboxd sync: %d copied, %d failed", report.synced, len(report.failed))
