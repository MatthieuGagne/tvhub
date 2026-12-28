"""Film identity: external ids resolve to one film row and attach under one rule.

No caller writes an external id itself: `find_or_create` and `attach` are the only
writers, and `attach` never overwrites or steals an id.
"""

import logging
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

from . import library
from .tmdb import Tmdb, TmdbError, TmdbNotFound

log = logging.getLogger(__name__)

_REF_COLUMNS = ("tmdb_id", "letterboxd_slug", "justwatch_id")


@dataclass(frozen=True)
class Conflict:
    """An id that was not written: another film owns it, or this row holds a different value."""

    column: str
    value: object
    owner_id: int | None


def attach(
    conn: sqlite3.Connection, film_id: int, *, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None,
) -> list[Conflict]:
    """Fill empty id columns on one row; return every id that was refused."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    row = conn.execute("SELECT tmdb_id, letterboxd_slug, justwatch_id FROM film WHERE id = ?", (film_id,)).fetchone()
    conflicts: list[Conflict] = []
    for column in _REF_COLUMNS:
        value = refs[column]
        if value is None:
            continue
        current = row[column] if row is not None else None
        if current == value:
            continue
        owner = conn.execute(
            f"SELECT id FROM film WHERE {column} = ? AND id != ?", (value, film_id)
        ).fetchone()
        if owner is not None:
            conflicts.append(Conflict(column, value, owner["id"]))
            continue
        if current is not None:
            conflicts.append(Conflict(column, value, None))
            continue
        cur = conn.execute(
            f"""UPDATE film SET {column} = ? WHERE id = ? AND {column} IS NULL
                AND NOT EXISTS (SELECT 1 FROM film WHERE {column} = ?)""",
            (value, film_id, value),
        )
        if cur.rowcount == 1:
            continue
        winner = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (value,)).fetchone()
        conflicts.append(Conflict(column, value, winner["id"] if winner else None))
    return conflicts


def log_conflicts(film_id: int, conflicts: list[Conflict]) -> None:
    for conflict in conflicts:
        if conflict.owner_id is None:
            log.warning("film %d: keeping existing %s; %r conflicts with it", film_id, conflict.column, conflict.value)
        else:
            log.warning(
                "film %d: keeping existing %s; %r is already on film %d",
                film_id, conflict.column, conflict.value, conflict.owner_id,
            )


def _lookup(conn: sqlite3.Connection, refs: dict[str, object]) -> int | None:
    for column in _REF_COLUMNS:
        if refs[column] is None:
            continue
        row = conn.execute(f"SELECT id FROM film WHERE {column} = ?", (refs[column],)).fetchone()
        if row is not None:
            return row["id"]
    return None


def find_or_create(
    conn: sqlite3.Connection, *, title: str, year: int | None, tmdb_id: int | None = None,
    letterboxd_slug: str | None = None, justwatch_id: str | None = None, poster_url: str | None = None,
) -> int:
    """Reuse the row sharing the highest-priority id, or insert a stub row."""
    refs = {"tmdb_id": tmdb_id, "letterboxd_slug": letterboxd_slug, "justwatch_id": justwatch_id}
    film_id = _lookup(conn, refs)
    if film_id is None:
        try:
            return conn.execute(
                """INSERT INTO film (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (title, year, poster_url, tmdb_id, letterboxd_slug, justwatch_id, library.STUB_FETCHED_AT),
            ).lastrowid
        except sqlite3.IntegrityError:
            film_id = _lookup(conn, refs)
            if film_id is None:
                raise
    log_conflicts(film_id, attach(conn, film_id, **refs))
    return film_id


def resolve_tmdb(
    connect: Callable[[], AbstractContextManager[sqlite3.Connection]], tmdb: Tmdb, tmdb_id: int, *, now: str,
    title: str | None = None, year: int | None = None, justwatch_id: str | None = None,
) -> int:
    """Film row for a TMDB id, creating it from TMDB details. Falls back to hints only when given.

    `connect` is opened per database block so the TMDB request runs outside any transaction.
    """
    with connect() as conn:
        row = library.get_film_by_tmdb(conn, tmdb_id)
        if row is not None:
            return row["id"]
    details = None
    try:
        details = tmdb.details(tmdb_id)
    except TmdbNotFound:
        raise
    except TmdbError:
        if title is None:
            raise
        log.warning("TMDB unavailable; creating film %s from hints", tmdb_id)
    with connect() as conn:
        film_id = find_or_create(
            conn,
            title=details.title if details else title,
            year=details.year if details else year,
            tmdb_id=tmdb_id,
            justwatch_id=justwatch_id,
        )
        if details is not None:
            library.update_film_details(conn, film_id, details, now)
    return film_id
