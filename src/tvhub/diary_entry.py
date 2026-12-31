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


def parse_tags(value: str | None) -> tuple[str, ...]:
    """Comma-separated tags, as stored and as the CLI takes them."""
    return clean_tags((value or "").split(","))


def from_row(row: Mapping[str, Any]) -> LogRequest:
    """The editable fields of a diary_entry row (or one selecting d.*), as update takes them."""
    return LogRequest(
        watched_date=date.fromisoformat(row["watched_date"]),
        rating=row["rating"],
        review=row["review_text"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        tags=parse_tags(row["tags"]),
    )


def _values(req: LogRequest) -> tuple:
    """req's values in EDITABLE_COLUMNS order."""
    return (
        req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch), req.review,
        ",".join(req.tags) or None,
    )


_INSERT = (
    f"INSERT INTO diary_entry (film_id, {', '.join(EDITABLE_COLUMNS)}, origin) "
    f"VALUES (?, {', '.join('?' for _ in EDITABLE_COLUMNS)}, ?)"
)
# An entry already on Letterboxd ('synced', or 'syncing' mid-claim) becomes dirty so the edit reaches it.
_UPDATE = (
    f"UPDATE diary_entry SET {', '.join(f'{col} = ?' for col in EDITABLE_COLUMNS)}, "
    "lb_sync_state = CASE WHEN lb_sync_state IN ('synced', 'syncing') THEN 'dirty' ELSE lb_sync_state END "
    "WHERE id = ? AND lb_sync_state != 'deleted'"
)


def insert(conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str) -> int:
    """Insert a new diary entry; the caller applies the rewatch and playlist rules."""
    return conn.execute(_INSERT, (film_id, *_values(req), origin)).lastrowid


def update(conn: sqlite3.Connection, entry_id: int, req: LogRequest) -> bool:
    """Overwrite an entry's editable fields; one already on Letterboxd becomes dirty. False if gone or deleted."""
    return conn.execute(_UPDATE, (*_values(req), entry_id)).rowcount == 1
