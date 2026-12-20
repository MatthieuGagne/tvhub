"""Copies tvhub diary entries to Letterboxd. The only module that writes to Letterboxd."""

import html
import json
import logging
import re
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
class WatchlistReport:
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)   # (slug or film title, error)
    unsynced: list[str] = field(default_factory=list)              # titles with no Letterboxd film
    error: str | None = None                                       # live read failed; nothing pushed


@dataclass
class SyncReport:
    synced: int = 0
    failed: list[tuple[int, str]] = field(default_factory=list)
    planned: list[int] = field(default_factory=list)
    watchlist: WatchlistReport | None = None


def request_from_row(row) -> LogRequest:
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=tuple(t for t in (row["tags"] or "").split(",") if t),
    )


def _short_link(lid: str) -> str:
    """Entry ids are stored as boxd.it short links, the form the Letterboxd import uses."""
    return f"https://boxd.it/{lid}"


def _entry_id(output: str) -> str | None:
    """`lbd log` prints the API response: {"logEntry": {"id": "<viewing LID>", ...}}."""
    try:
        data = json.loads(output)
    except ValueError:
        return None
    entry = data.get("logEntry") if isinstance(data, dict) else None
    if isinstance(entry, dict) and entry.get("id") is not None:
        return _short_link(str(entry["id"]))
    return None


@dataclass(frozen=True)
class DiaryEntry:
    slug: str
    watched_date: str
    rating: float | None
    entry_id: str


@dataclass
class BackfillReport:
    updated: int = 0
    unmatched: list[int] = field(default_factory=list)
    ambiguous: list[int] = field(default_factory=list)


_DIARY_ROW_RE = re.compile(r"<tr\b[^>]*\bdiary-entry-row\b[^>]*>.*?</tr>", re.S)
_SLUG_RE = re.compile(r'\b(?:data-viewingable-slug|data-item-slug)="([^"]+)"')
_DATE_RE = re.compile(r'href="[^"]*/for/(\d{4})/(\d{2})/(\d{1,2})/"')
_VIEWING_ID_RE = re.compile(r'\bdata-viewing-id="([^"]+)"')
_LIKEABLE_RE = re.compile(r"""\bdata-likeable-identifier=(['"])(.*?)\1""", re.S)
_RATING_INPUT_RE = re.compile(r'<input\b[^>]*\bclass="[^"]*\bdiary-rating-\d+\b[^"]*"[^>]*>', re.S)
_RATING_VALUE_RE = re.compile(r'\bvalue="(\d+)"')
_RATED_SPAN_RE = re.compile(r'<span\b[^>]*\bclass="[^"]*\brated-(\d+)\b[^"]*"', re.S)
_LINK_TAG_RE = re.compile(r"<a\b[^>]*>", re.S)
_ATTR_RE = re.compile(r'([\w-]+)\s*=\s*"([^"]*)"')


def _viewing_lid(row: str, viewing_id: str) -> str | None:
    for _, raw in _LIKEABLE_RE.findall(row):
        try:
            data = json.loads(html.unescape(raw))
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if viewing_id and data.get("uid") != f"viewing:{viewing_id}":
            continue
        lid = data.get("lid")
        if lid:
            return str(lid)
    return None


def _row_rating(row: str) -> float | None:
    rating_input = _RATING_INPUT_RE.search(row)
    if rating_input is not None:
        value = _RATING_VALUE_RE.search(rating_input.group(0))
        if value is not None:
            return int(value.group(1)) / 2
    rated = _RATED_SPAN_RE.search(row)
    return int(rated.group(1)) / 2 if rated is not None else None


def parse_diary_html(page: str) -> list[DiaryEntry]:
    """Diary rows from a Letterboxd /{user}/films/diary/ page, with the viewing LID from its like component."""
    entries = []
    for match in _DIARY_ROW_RE.finditer(page):
        row = match.group(0)
        slug_match = _SLUG_RE.search(row)
        date_match = _DATE_RE.search(row)
        if slug_match is None or date_match is None:
            continue
        viewing_id = _VIEWING_ID_RE.search(row)
        entry_id = _viewing_lid(row, viewing_id.group(1) if viewing_id else "")
        if entry_id is None:
            continue
        year, month, day = (int(part) for part in date_match.groups())
        entries.append(
            DiaryEntry(
                slug=html.unescape(slug_match.group(1)),
                watched_date=f"{year:04d}-{month:02d}-{day:02d}",
                rating=_row_rating(row),
                entry_id=_short_link(entry_id),
            )
        )
    return entries


def next_diary_page(page: str) -> str | None:
    for tag in _LINK_TAG_RE.findall(page):
        attrs = dict(_ATTR_RE.findall(tag))
        if "next" in attrs.get("class", "").split():
            href = html.unescape(attrs.get("href", "")).strip()
            return href or None
    return None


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

    def backfill_entry_ids(self, *, dry_run: bool = False) -> BackfillReport:
        """Fill lb_entry_id on synced entries from the user's Letterboxd diary (read-only)."""
        report = BackfillReport()
        with self.connect() as conn:
            candidates = [
                row
                for row in library.list_diary(conn)
                if row["lb_sync_state"] == "synced" and not (row["lb_entry_id"] or "").strip()
            ]
        if not candidates:
            return report
        candidate_keys = {(row["letterboxd_slug"], row["watched_date"]) for row in candidates}
        diary: dict[tuple[str | None, str], list[DiaryEntry]] = {}
        username = self.letterboxd.username()
        path: str | None = f"/{username}/films/diary/"
        visited: set[str] = set()
        while path and path not in visited and not candidate_keys <= diary.keys():
            visited.add(path)
            page = self.letterboxd.web_get(path)
            for entry in parse_diary_html(page):
                diary.setdefault((entry.slug, entry.watched_date), []).append(entry)
            path = next_diary_page(page)

        resolved: dict[int, DiaryEntry] = {}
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
                cur = conn.execute(
                    """UPDATE diary_entry SET lb_entry_id = ?
                       WHERE id = ? AND lb_sync_state = 'synced'
                         AND (lb_entry_id IS NULL OR TRIM(lb_entry_id) = '')""",
                    (entry.entry_id, row["id"]),
                )
                changed = cur.rowcount == 1
            if changed:
                report.updated += 1
        return report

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

    def mirror_watchlist(self) -> WatchlistReport:
        report = WatchlistReport()
        with self.connect() as conn:
            films = library.watchlist_films(conn)
        desired: list[str] = []
        for row in films:
            try:
                desired.append(self._slug(row))
            except NotOnLetterboxd:
                report.unsynced.append(row["title"])
            except LbdMissing:
                raise
            except LbdError as e:
                report.failed.append((row["title"], str(e)))
        try:
            live = self.letterboxd.watchlist(self.letterboxd.username())
        except LbdMissing:
            raise
        except LbdError as e:
            report.error = str(e)
            return report
        if not desired and live:
            report.error = "tvhub Watchlist is empty; not removing Letterboxd watchlist entries"
            return report
        live_set, desired_set = set(live), set(desired)
        # A transient lookup failure leaves a film out of `desired`; never remove on a partial picture.
        removals = [] if report.failed else [s for s in dict.fromkeys(live) if s not in desired_set]
        for slug, push, done in (
            *((s, self.letterboxd.watchlist_add, report.added) for s in desired if s not in live_set),
            *((s, self.letterboxd.watchlist_remove, report.removed) for s in removals),
        ):
            try:
                push(slug)
            except LbdMissing:
                raise
            except LbdError as e:
                report.failed.append((slug, str(e)))
                continue
            done.append(slug)
        return report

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
        if not dry_run:
            report.watchlist = self.mirror_watchlist()
        return report
