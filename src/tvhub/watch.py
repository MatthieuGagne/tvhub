"""Recording a watch: every write a logged watch implies lives here (#206)."""

import sqlite3
from dataclasses import dataclass, replace
from typing import Literal

from . import diary_entry, library, play_session
from .errors import Conflict
from .models import LogRequest


@dataclass(frozen=True)
class FromSession:
    session_id: int


@dataclass(frozen=True)
class Manual:
    pass


@dataclass(frozen=True)
class SeenAnswer:
    pass


Origin = FromSession | Manual | SeenAnswer

EntryChoice = Literal["edit", "rewatch"]


def record_watch(
    conn: sqlite3.Connection,
    film_id: int,
    req: LogRequest,
    origin: Origin,
    now: str,
    *,
    entry_choice: EntryChoice | None = None,
    entry_id: int | None = None,
    base: LogRequest | None = None,
) -> int:
    """Log a watch and every related write; returns the diary entry id. The caller owns the transaction."""
    written = _write_diary_entry(conn, film_id, req, entry_choice, entry_id, base)
    library.add_seen_film(conn, film_id, "diary", now)
    if "abandoned" not in req.tags:
        library.remove_watched_from_playlists(conn, film_id)
    session_id = origin.session_id if isinstance(origin, FromSession) else None
    play_session.finish_for_watch(conn, film_id, now, entry_id=written, session_id=session_id)
    return written


def _write_diary_entry(
    conn: sqlite3.Connection,
    film_id: int,
    req: LogRequest,
    entry_choice: EntryChoice | None,
    entry_id: int | None,
    base: LogRequest | None,
) -> int:
    """The one rule for a logged watch (#307): edit, re-log, insert, or refuse.

    `entry_choice` is the app's explicit choice ("Edit my entry" / "I watched it again"). Its
    absence is an old-style request, which only inserts when the film has no entry yet, so an
    already-installed app can never duplicate or overwrite an existing entry.
    """
    latest = library.latest_diary_entry(conn, film_id)
    if entry_choice is None:
        if latest is not None:
            raise Conflict(f"film already has a diary entry (entry {latest['id']})")
        return diary_entry.insert(conn, film_id, req, "app")
    if latest is None:
        raise Conflict("this film has no diary entry to edit or re-log")
    if entry_id is not None and latest["id"] != entry_id:
        raise Conflict("the diary entry changed; reload and try again")
    current = diary_entry.from_row(latest)
    if base is not None and _changed(current, base):
        raise Conflict("the diary entry changed; reload and try again")
    if entry_choice == "edit":
        final = replace(req, watched_date=current.watched_date, rewatch=current.rewatch)
    else:  # "rewatch"
        final = replace(req, rewatch=True)
    diary_entry.update(conn, latest["id"], final)
    return latest["id"]


def _changed(current: LogRequest, base: LogRequest) -> bool:
    """Whether the entry's editable fields no longer match what the form loaded.

    Review is compared after the same strip-and-empty-to-None rule the request body applies, so a
    stored empty-string review matches the form's normalized None instead of a false refusal (#307).
    """
    return (
        current.watched_date != base.watched_date
        or current.rating != base.rating
        or _clean_review(current.review) != _clean_review(base.review)
        or current.liked != base.liked
        or current.tags != base.tags
    )


def _clean_review(review: str | None) -> str | None:
    return (review or "").strip() or None
