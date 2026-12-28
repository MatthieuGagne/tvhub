"""One-offs: give every film a TMDB id so TMDB can be the details source, then its TMDB poster."""

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field

from . import identity, library
from .recommend import titles_match
from .tmdb import Tmdb, TmdbError, TmdbMovie, TmdbUnavailable

SEARCH_DEPTH = 5


@dataclass(frozen=True)
class Match:
    film_id: int
    title: str
    year: int | None
    tmdb_id: int
    tmdb_title: str
    tmdb_year: int | None


@dataclass
class BackfillResult:
    matched: list[Match] = field(default_factory=list)
    unmatched: list[tuple[int, str, int | None]] = field(default_factory=list)
    conflicts: list[tuple[Match, int]] = field(default_factory=list)


@dataclass
class PosterBackfillResult:
    updated: int = 0
    skipped: int = 0
    failed: list[tuple[int, str, str]] = field(default_factory=list)


def _accept(hits: list[TmdbMovie], title: str, year: int | None) -> TmdbMovie | None:
    for hit in hits[:SEARCH_DEPTH]:
        if titles_match(hit.title, title) and (year is None or hit.year is None or abs(hit.year - year) <= 1):
            return hit
    # Diary titles can be English while TMDB's is the original; trust a year-close top hit.
    if year is not None and hits and hits[0].year is not None and abs(hits[0].year - year) <= 1:
        return hits[0]
    return None


def match_film(tmdb: Tmdb, title: str, year: int | None) -> TmdbMovie | None:
    hit = _accept(tmdb.search(title, year), title, year)
    if hit is not None or year is None:
        return hit
    # TMDB filters by exact year server-side; retry unfiltered for the ±1 tolerance.
    return _accept(tmdb.search(title, None), title, year)


def backfill_tmdb(connect: Callable[[], AbstractContextManager], tmdb: Tmdb, *, apply: bool) -> BackfillResult:
    result = BackfillResult()
    claimed: dict[int, int] = {}
    with connect() as conn:
        films = library.films_missing_tmdb(conn)
        for film in films:
            hit = match_film(tmdb, film["title"], film["year"])
            if hit is None:
                result.unmatched.append((film["id"], film["title"], film["year"]))
                continue
            match = Match(film["id"], film["title"], film["year"], hit.tmdb_id, hit.title, hit.year)
            other = library.film_id_for_tmdb(conn, hit.tmdb_id)
            if other is None:
                other = claimed.get(hit.tmdb_id)
            if other is not None:
                result.conflicts.append((match, other))
                continue
            if apply:
                conflicts = identity.attach(conn, film["id"], tmdb_id=hit.tmdb_id)
                if conflicts:
                    owner = conflicts[0].owner_id
                    result.conflicts.append((match, owner if owner is not None else film["id"]))
                    continue
                conn.commit()
            claimed[hit.tmdb_id] = film["id"]
            result.matched.append(match)
    return result


def backfill_posters(connect: Callable[[], AbstractContextManager], tmdb: Tmdb) -> PosterBackfillResult:
    """Set the TMDB poster on every film with a tmdb_id; a film TMDB has no poster for ends up with none."""
    result = PosterBackfillResult()
    with connect() as conn:
        for film in library.films_with_tmdb(conn):
            try:
                poster = tmdb.details(film["tmdb_id"]).poster_url
            except TmdbUnavailable:
                raise
            except TmdbError as e:
                result.failed.append((film["id"], film["title"], str(e)))
                continue
            if poster == film["poster_url"]:
                result.skipped += 1
                continue
            library.set_film_poster(conn, film["id"], poster)
            conn.commit()
            result.updated += 1
    return result
