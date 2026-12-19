"""Copies tvhub diary entries to Letterboxd. The only module that writes to Letterboxd."""

import json
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from . import library
from .letterboxd import LbdError, LbdMissing, LbdNotFound, Letterboxd
from .models import LogRequest

log = logging.getLogger(__name__)
CLAIM_TIMEOUT = timedelta(minutes=10)


class NotOnLetterboxd(Exception):
    pass


@dataclass
class SyncReport:
    synced: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)
    planned: list[int] = field(default_factory=list)


def request_from_row(row) -> LogRequest:
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=tuple(t for t in (row["tags"] or "").split(",") if t),
    )


def _entry_id(output: str) -> str | None:
    try:
        data = json.loads(output)
    except ValueError:
        return None
    value = data.get("id") if isinstance(data, dict) else None
    return str(value) if value is not None else None


class LetterboxdSync:
    def __init__(
        self, connect: Callable[[], AbstractContextManager], letterboxd: Letterboxd, now: Callable[[], str]
    ) -> None:
        self.connect = connect
        self.letterboxd = letterboxd
        self.now = now

    def status(self) -> dict[str, int]:
        with self.connect() as conn:
            return library.sync_counts(conn)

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
            if not library.set_film_slug(conn, row["film_id"], slug):
                raise NotOnLetterboxd(f"Letterboxd film {slug} is already linked to another tvhub film")
        return slug

    def run(self, *, dry_run: bool = False) -> SyncReport:
        report = SyncReport()
        stale_before = (datetime.fromisoformat(self.now()) - CLAIM_TIMEOUT).isoformat()
        with self.connect() as conn:
            if not dry_run:
                library.release_stale_claims(conn, stale_before)
            queue = library.sync_queue(conn)
        for row in queue:
            if dry_run:
                report.planned.append(row["id"])
                continue
            with self.connect() as conn:
                if not library.claim_diary_entry(conn, row["id"], self.now()):
                    log.info("entry %s: claim lost to another run", row["id"])
                    continue
                claimed = library.sync_entry(conn, row["id"])
            if claimed is None:
                continue
            try:
                output = self.letterboxd.log(self._slug(claimed), request_from_row(claimed))
            except LbdMissing:
                with self.connect() as conn:
                    library.release_claim(conn, row["id"])
                raise
            except (LbdError, NotOnLetterboxd) as e:
                with self.connect() as conn:
                    library.mark_sync_failed(conn, row["id"], str(e))
                report.failed.append((row["id"], str(e)))
                continue
            lb_entry_id = _entry_id(output)
            if lb_entry_id is None:
                log.info("entry %s: lbd output had no entry id", row["id"])
            with self.connect() as conn:
                library.mark_synced(conn, row["id"], self.now(), lb_entry_id)
            report.synced += 1
        return report
