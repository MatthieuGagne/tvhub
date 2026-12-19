"""TMDB (themoviedb.org) client: film details and recommendation candidates."""

import logging
import re
from dataclasses import dataclass
from typing import Any

import httpx

BASE_URL = "https://api.themoviedb.org/3"
TIMEOUT_S = 15.0
CAST_LIMIT = 5
POSTER_BASE_URL = "https://image.tmdb.org/t/p/w342"

_API_KEY_RE = re.compile(r"api_key=[^&\s\"']*")


class _RedactApiKey(logging.Filter):
    """Keep the v3 API key out of httpx request logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = _API_KEY_RE.sub("api_key=***", record.getMessage())
        record.msg = message
        record.args = ()
        return True


def _install_log_redaction() -> None:
    logger = logging.getLogger("httpx")
    if not any(isinstance(f, _RedactApiKey) for f in logger.filters):
        logger.addFilter(_RedactApiKey())


_install_log_redaction()


class TmdbError(Exception):
    pass


class TmdbNotFound(TmdbError):
    pass


class TmdbUnavailable(TmdbError):
    """No TMDB API key is configured."""


@dataclass(frozen=True)
class TmdbMovie:
    tmdb_id: int
    title: str
    year: int | None
    vote_average: float = 0.0
    vote_count: int = 0


@dataclass(frozen=True)
class TmdbDetails:
    tmdb_id: int
    title: str
    year: int | None
    runtime: int | None
    director: str | None
    collection_id: int | None
    directors: tuple[tuple[int, str], ...] = ()
    cast: tuple[tuple[int, str], ...] = ()
    poster_url: str | None = None


def poster_url(poster_path: str | None) -> str | None:
    return POSTER_BASE_URL + poster_path if poster_path else None


def _year(release_date: str | None) -> int | None:
    return int(release_date[:4]) if release_date and release_date[:4].isdigit() else None


def _movie(raw: dict[str, Any]) -> TmdbMovie:
    return TmdbMovie(
        tmdb_id=int(raw["id"]),
        title=str(raw.get("title") or raw.get("original_title") or ""),
        year=_year(raw.get("release_date")),
        vote_average=float(raw.get("vote_average") or 0.0),
        vote_count=int(raw.get("vote_count") or 0),
    )


class Tmdb:
    def __init__(self, api_key: str | None, *, transport: httpx.BaseTransport | None = None) -> None:
        self.api_key = api_key
        headers = {"Authorization": f"Bearer {api_key}"} if api_key and len(api_key) > 40 else {}
        self._params = {"api_key": api_key} if api_key and not headers else {}
        self._http = httpx.Client(base_url=BASE_URL, headers=headers, timeout=TIMEOUT_S, transport=transport)

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        if not self.api_key:
            raise TmdbUnavailable("TMDB_API_KEY is not set")
        try:
            response = self._http.get(path, params={**self._params, **params})
        except httpx.HTTPError as e:
            raise TmdbError(f"GET {path}: {e}") from e
        if response.status_code == 401:
            raise TmdbError("TMDB rejected the API key")
        if response.status_code == 404:
            raise TmdbNotFound(f"GET {path} -> HTTP 404")
        if response.status_code >= 400:
            raise TmdbError(f"GET {path} -> HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as e:
            raise TmdbError(f"GET {path}: invalid JSON: {e}") from e

    def _movies(self, path: str, **params: Any) -> list[TmdbMovie]:
        return [_movie(r) for r in self._get(path, **params).get("results", []) if r.get("id")]

    def search(self, title: str, year: int | None) -> list[TmdbMovie]:
        params: dict[str, Any] = {"query": title}
        if year is not None:
            params["year"] = year
        return self._movies("/search/movie", **params)

    def details(self, tmdb_id: int) -> TmdbDetails:
        raw = self._get(f"/movie/{tmdb_id}", append_to_response="credits")
        credits = raw.get("credits") or {}
        directors = tuple((int(p["id"]), str(p["name"])) for p in credits.get("crew", []) if p.get("job") == "Director")
        cast = tuple((int(p["id"]), str(p["name"])) for p in credits.get("cast", [])[:CAST_LIMIT])
        collection = raw.get("belongs_to_collection") or {}
        return TmdbDetails(
            tmdb_id=int(raw["id"]),
            title=str(raw.get("title") or ""),
            year=_year(raw.get("release_date")),
            runtime=raw.get("runtime") or None,
            director=", ".join(name for _, name in directors) or None,
            collection_id=collection.get("id"),
            directors=directors,
            cast=cast,
            poster_url=poster_url(raw.get("poster_path")),
        )

    def recommendations(self, tmdb_id: int) -> list[TmdbMovie]:
        return self._movies(f"/movie/{tmdb_id}/recommendations")

    def top_rated(self, page: int) -> list[TmdbMovie]:
        return self._movies("/movie/top_rated", page=page)

    def discover_with_person(self, person_id: int, min_votes: int) -> list[TmdbMovie]:
        return self._movies(
            "/discover/movie", with_people=person_id, sort_by="vote_average.desc", **{"vote_count.gte": min_votes}
        )
