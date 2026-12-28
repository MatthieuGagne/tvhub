"""Recording a watch: every write a logged watch implies lives here (#206)."""

import sqlite3
from dataclasses import dataclass

from . import library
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


def record_watch(
    conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: Origin, now: str
) -> int:
    """Log a watch and every related write; returns the diary entry id. The caller owns the transaction."""
    entry_id = _write_diary_entry(conn, film_id, req)
    library.add_seen_film(conn, film_id, "diary", now)
    if "abandoned" not in req.tags:
        library.remove_watched_from_playlists(conn, film_id)
    if isinstance(origin, FromSession):
        library.close_session(conn, origin.session_id, "finished", now, entry_id)
    library.finish_film_sessions(conn, film_id, now)
    return entry_id


def _write_diary_entry(conn: sqlite3.Connection, film_id: int, req: LogRequest) -> int:
    previous = library.latest_diary_entry(conn, film_id) if req.rewatch else None
    if previous is not None:
        library.update_diary_entry(conn, previous["id"], req)
        return previous["id"]
    return library.insert_diary_entry(conn, film_id, req, "app")
