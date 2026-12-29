"""Seen sessions: rate films the user has already seen."""

import sqlite3
from typing import Any

from . import library
from .pools import SEED_LIMIT, build_pool
from .text import plain
from .tmdb import GENRES, TmdbError

STATUSES = ("seen", "abandoned", "vague", "not_seen", "want")
WANT_PLAYLIST = library.WATCHLIST
CANDIDATE_MIN_VOTES = 1000
DISCOVER_PAGES = 5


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
            raise ValueError(f"no person found on TMDB for {person!r}")
    year_from = decade - decade % 10 if decade is not None else None
    year_to = year_from + 9 if year_from is not None else None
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
) -> list[dict]:
    genre_key = genre.strip().lower() if genre is not None else None
    if genre_key is not None and genre_key not in GENRES:
        raise ValueError(f"unknown genre: {genre!r}; valid genres: {', '.join(sorted(GENRES))}")
    if limit <= 0:
        return []
    excluded_tmdb, excluded_titles = library.excluded_film_ids(
        conn, include_want=True, include_session_answers=True
    )
    if genre_key is None and decade is None and person is None:
        pool = build_pool(tmdb, library.seed_films(conn)[:SEED_LIMIT], excluded_tmdb, excluded_titles)
        if pool is None:
            raise TmdbError(
                "TMDB request failed while picking candidates; try again or pass --genre/--decade/--person"
            )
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
