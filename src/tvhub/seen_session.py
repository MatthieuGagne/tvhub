"""Seen sessions: rate films the user has already seen."""

import sqlite3
from datetime import datetime
from typing import Any

from . import library
from .models import LogRequest
from .pools import SEED_LIMIT, build_pool
from .text import plain
from .tmdb import GENRES, TmdbError

STATUSES = ("seen", "abandoned", "vague", "not_seen", "want")
WANT_PLAYLIST = "From seen sessions"
CANDIDATE_MIN_VOTES = 1000
DISCOVER_PAGES = 5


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


def _excluded(conn: sqlite3.Connection) -> tuple[set[int], set[str]]:
    rows = conn.execute(
        """SELECT f.tmdb_id, f.title FROM film f WHERE f.id IN (
             SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted'
             UNION SELECT film_id FROM seen_film
             UNION SELECT film_id FROM seen_session_answer
             UNION SELECT e.film_id FROM playlist_entry e
               JOIN playlist p ON p.id = e.playlist_id
               WHERE p.source = 'local' AND p.name = ?)""",
        (WANT_PLAYLIST,),
    ).fetchall()
    return (
        {r["tmdb_id"] for r in rows if r["tmdb_id"] is not None},
        {plain(r["title"]) for r in rows},
    )


def _discover(
    tmdb: Any,
    genre_id: int | None,
    decade: int | None,
    person: str | None,
    excluded_tmdb: set[int],
    excluded_titles: set[str],
    limit: int,
) -> list[tuple[int, str, int | None]]:
    person_id = None
    if person is not None:
        person_id = tmdb.search_person(person)
        if person_id is None:
            return []
    year_from = decade
    year_to = decade + 9 if decade is not None else None
    skipped = set(excluded_tmdb)
    picked: list[tuple[int, str, int | None]] = []
    for page in range(1, DISCOVER_PAGES + 1):
        batch = tmdb.discover(
            genre_id=genre_id,
            year_from=year_from,
            year_to=year_to,
            person_id=person_id,
            min_votes=CANDIDATE_MIN_VOTES,
            page=page,
        )
        if not batch:
            break
        for m in batch:
            if m.tmdb_id in skipped or plain(m.title) in excluded_titles:
                continue
            skipped.add(m.tmdb_id)
            picked.append((m.tmdb_id, m.title, m.year))
            if len(picked) >= limit:
                return picked
    return picked


def candidates(
    conn: sqlite3.Connection,
    tmdb: Any,
    *,
    genre: str | None = None,
    decade: int | None = None,
    person: str | None = None,
    limit: int = 50,
    now: datetime,
) -> list[dict]:
    del now  # kept in the signature for callers; exclusions do not depend on the clock
    genre_key = genre.strip().lower() if genre is not None else None
    if genre_key is not None and genre_key not in GENRES:
        raise ValueError(f"unknown genre: {genre!r}; valid genres: {', '.join(sorted(GENRES))}")
    if limit <= 0:
        return []
    excluded_tmdb, excluded_titles = _excluded(conn)
    if genre_key is None and decade is None and person is None:
        pool = build_pool(tmdb, library.seed_films(conn, SEED_LIMIT), excluded_tmdb, excluded_titles)
        if pool is None:
            raise TmdbError("TMDB unavailable")
        picked = [(c.tmdb_id, c.title, c.year) for c in pool[:limit]]
    else:
        genre_id = GENRES[genre_key] if genre_key is not None else None
        picked = _discover(tmdb, genre_id, decade, person, excluded_tmdb, excluded_titles, limit)[:limit]

    out: list[dict] = []
    for tmdb_id, title, year in picked:
        director = None
        genres: list[str] = []
        try:
            details = tmdb.details(tmdb_id)
        except TmdbError:
            details = None
        if details is not None:
            title = details.title or title
            year = details.year if details.year is not None else year
            director = details.director
            genres = list(details.genres)
        out.append({
            "tmdb_id": tmdb_id,
            "title": title,
            "year": year,
            "director": director,
            "genres": genres,
        })
    return out
