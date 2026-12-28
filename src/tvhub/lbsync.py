"""Copies tvhub diary entries to Letterboxd. The only module that writes to Letterboxd."""

import html
import json
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import date

from . import identity
from .letterboxd import LbdNotFound, Letterboxd
from .models import LogRequest


class NotOnLetterboxd(Exception):
    pass


def request_from_row(row) -> LogRequest:
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=tuple(t for t in (row["tags"] or "").split(",") if t),
    )


_SHORT_LINK_PREFIX = "https://boxd.it/"


def _short_link(lid: str) -> str:
    """Entry ids are stored as boxd.it short links, the form the Letterboxd import uses."""
    return f"{_SHORT_LINK_PREFIX}{lid}"


def _lid(lb_entry_id: str | None) -> str | None:
    """The boxd.it code, which is the id Letterboxd's entry API takes."""
    lid = (lb_entry_id or "").strip().removeprefix(_SHORT_LINK_PREFIX).strip("/")
    return lid or None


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
