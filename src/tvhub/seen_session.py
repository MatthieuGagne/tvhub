"""Seen sessions: rate films the user has already seen."""

import sqlite3
from datetime import datetime
from typing import Any

from . import library
from .models import LogRequest

STATUSES = ("seen", "abandoned", "vague", "not_seen", "want")
WANT_PLAYLIST = "From seen sessions"


def _film(conn: sqlite3.Connection, tmdb: Any, tmdb_id: int, now: str) -> tuple[int, str]:
    row = library.get_film_by_tmdb(conn, tmdb_id)
    if row is not None:
        return row["id"], row["title"]
    details = tmdb.details(tmdb_id)
    film_id = library.find_or_create_film(
        conn, title=details.title, year=details.year, tmdb_id=tmdb_id
    )
    library.update_film_details(conn, film_id, details, now)
    return film_id, details.title


def answer(
    conn: sqlite3.Connection,
    tmdb: Any,
    tmdb_id: int,
    status: str,
    *,
    rating: float | None = None,
    review: str | None = None,
    liked: bool = False,
    now: datetime,
) -> dict:
    if status not in STATUSES:
        raise ValueError(f"unknown answer: {status!r}")
    if status == "seen" and rating is None:
        raise ValueError("a seen answer requires a rating")
    now_iso = now.isoformat()
    film_id, title = _film(conn, tmdb, tmdb_id, now_iso)
    diary_entry_id = None
    if status in ("seen", "abandoned"):
        tags = ("abandoned",) if status == "abandoned" else ()
        diary_entry_id = library.add_diary_entry(
            conn,
            film_id,
            LogRequest(
                watched_date=now.date(),
                rating=rating,
                review=review,
                liked=liked,
                tags=tags,
            ),
            "app",
        )
    elif status == "vague":
        library.add_seen_film(conn, film_id, "session", now_iso)
    elif status == "want":
        playlist_id = library.local_playlist_id(conn, WANT_PLAYLIST)
        library.add_playlist_entry(conn, playlist_id, film_id, now_iso)
    library.record_session_answer(conn, film_id, status, now_iso)
    return {
        "film_id": film_id,
        "title": title,
        "status": status,
        "diary_entry_id": diary_entry_id,
    }
