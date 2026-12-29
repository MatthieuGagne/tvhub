"""TMDB (themoviedb.org) client: film details and recommendation candidates."""

import logging
import re
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import httpx

from .ratelimit import RateLimiter
from .tls import default_ssl_context

log = logging.getLogger(__name__)

BASE_URL = "https://api.themoviedb.org/3"
TIMEOUT_S = 15.0
META_WORKERS = 8
CAST_LIMIT = 5
# Trailer choice: official English, official French, then anything else.
TRAILER_LANGUAGES = ("en", "fr")
IMAGE_BASE_URL = "https://image.tmdb.org/t/p/"

# TMDB's fixed movie genre list, lower-case names.
GENRES = {
    "action": 28,
    "adventure": 12,
    "animation": 16,
    "comedy": 35,
    "crime": 80,
    "documentary": 99,
    "drama": 18,
    "family": 10751,
    "fantasy": 14,
    "history": 36,
    "horror": 27,
    "music": 10402,
    "mystery": 9648,
    "romance": 10749,
    "science fiction": 878,
    "tv movie": 10770,
    "thriller": 53,
    "war": 10752,
    "western": 37,
}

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
    release_date: str | None = None
    poster_path: str | None = None
    original_title: str | None = None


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
    overview: str | None = None
    trailer_key: str | None = None
    genres: tuple[str, ...] = ()
    keywords: tuple[tuple[int, str], ...] = ()
    release_date: str | None = None
    vote_average: float = 0.0
    vote_count: int = 0
    backdrop_url: str | None = None
    countries: tuple[str, ...] = ()


def _image_url(path: str | None, size: str) -> str | None:
    return f"{IMAGE_BASE_URL}{size}{path}" if path else None


def poster_url(poster_path: str | None) -> str | None:
    return _image_url(poster_path, "w342")


def backdrop_url(backdrop_path: str | None) -> str | None:
    return _image_url(backdrop_path, "w780")


def _year(release_date: str | None) -> int | None:
    return int(release_date[:4]) if release_date and release_date[:4].isdigit() else None


def trailer_key(videos: list[dict[str, Any]]) -> str | None:
    """YouTube key of the preferred trailer, None when the film has none."""

    def rank(video: dict[str, Any]) -> tuple[int, int]:
        language = video.get("iso_639_1")
        language_rank = TRAILER_LANGUAGES.index(language) if language in TRAILER_LANGUAGES else len(TRAILER_LANGUAGES)
        return (0, language_rank) if video.get("official") else (1, 0)

    trailers = [v for v in videos if v.get("site") == "YouTube" and v.get("type") == "Trailer" and v.get("key")]
    return min(trailers, key=rank)["key"] if trailers else None


def _movie(raw: dict[str, Any]) -> TmdbMovie:
    return TmdbMovie(
        tmdb_id=int(raw["id"]),
        title=str(raw.get("title") or raw.get("original_title") or ""),
        year=_year(raw.get("release_date")),
        vote_average=float(raw.get("vote_average") or 0.0),
        vote_count=int(raw.get("vote_count") or 0),
        release_date=raw.get("release_date") or None,
        poster_path=raw.get("poster_path") or None,
        original_title=raw.get("original_title") or None,
    )


class Tmdb:
    def __init__(
        self,
        api_key: str | None,
        *,
        transport: httpx.BaseTransport | None = None,
        rate: float = 0.0,
    ) -> None:
        self.api_key = api_key
        headers = {"Authorization": f"Bearer {api_key}"} if api_key and len(api_key) > 40 else {}
        self._params = {"api_key": api_key} if api_key and not headers else {}
        self._http = httpx.Client(
            base_url=BASE_URL, headers=headers, timeout=TIMEOUT_S, transport=transport,
            verify=default_ssl_context(),
        )
        self._limiter = RateLimiter(rate)

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        self._limiter.acquire()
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

    def search(self, title: str, year: int | None, language: str | None = None) -> list[TmdbMovie]:
        params: dict[str, Any] = {"query": title}
        if year is not None:
            params["year"] = year
        if language is not None:
            params["language"] = language
        return self._movies("/search/movie", **params)

    def details(self, tmdb_id: int) -> TmdbDetails:
        raw = self._get(
            f"/movie/{tmdb_id}",
            append_to_response="credits,videos,keywords",
            include_video_language=",".join(TRAILER_LANGUAGES),
        )
        credits = raw.get("credits") or {}
        directors = tuple((int(p["id"]), str(p["name"])) for p in credits.get("crew", []) if p.get("job") == "Director")
        cast = tuple((int(p["id"]), str(p["name"])) for p in credits.get("cast", [])[:CAST_LIMIT])
        keywords = tuple(
            (int(k["id"]), str(k["name"])) for k in (raw.get("keywords") or {}).get("keywords", [])
        )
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
            overview=raw.get("overview") or None,
            trailer_key=trailer_key((raw.get("videos") or {}).get("results", [])),
            genres=tuple(str(g["name"]) for g in raw.get("genres") or () if g.get("name")),
            keywords=keywords,
            release_date=raw.get("release_date") or None,
            vote_average=float(raw.get("vote_average") or 0.0),
            vote_count=int(raw.get("vote_count") or 0),
            backdrop_url=backdrop_url(raw.get("backdrop_path")),
            countries=tuple(
                str(c.get("iso_3166_1"))
                for c in raw.get("production_countries") or ()
                if c.get("iso_3166_1")
            ),
        )

    def french_title(self, tmdb_id: int) -> str | None:
        """The Canadian-French (fr-CA) title, or None when TMDB has no French title."""
        raw = self._get(f"/movie/{tmdb_id}", language="fr-CA")
        return str(raw.get("title") or "").strip() or None

    def recommendations(self, tmdb_id: int, page: int = 1) -> list[TmdbMovie]:
        return self._movies(f"/movie/{tmdb_id}/recommendations", page=page)

    def top_rated(self, page: int) -> list[TmdbMovie]:
        return self._movies("/movie/top_rated", page=page)

    def discover_with_person(self, person_id: int, min_votes: int, page: int = 1) -> list[TmdbMovie]:
        return self._movies(
            "/discover/movie",
            with_people=person_id,
            sort_by="popularity.desc",
            page=page,
            **{"vote_count.gte": min_votes},
        )

    def discover_with_keyword(
        self, keyword_id: int, *, min_votes: int, released_after: str | None = None, page: int = 1
    ) -> list[TmdbMovie]:
        params: dict[str, Any] = {
            "with_keywords": keyword_id,
            "sort_by": "popularity.desc",
            "vote_count.gte": min_votes,
            "page": page,
        }
        if released_after is not None:
            params["primary_release_date.gte"] = released_after
        return self._movies("/discover/movie", **params)

    def discover(
        self,
        *,
        genre_id: int | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        person_id: int | None = None,
        min_votes: int = 1000,
        page: int = 1,
    ) -> list[TmdbMovie]:
        params: dict[str, Any] = {
            "sort_by": "vote_count.desc",
            "vote_count.gte": min_votes,
            "page": page,
        }
        if genre_id is not None:
            params["with_genres"] = genre_id
        if person_id is not None:
            params["with_people"] = person_id
        if year_from is not None:
            params["primary_release_date.gte"] = f"{year_from}-01-01"
        if year_to is not None:
            params["primary_release_date.lte"] = f"{year_to}-12-31"
        return self._movies("/discover/movie", **params)

    def search_person(self, name: str) -> int | None:
        results = self._get("/search/person", query=name).get("results") or []
        return int(results[0]["id"]) if results and results[0].get("id") is not None else None

    def search_keyword(self, name: str) -> int | None:
        results = self._get("/search/keyword", query=name).get("results") or []
        return int(results[0]["id"]) if results and results[0].get("id") is not None else None

    def discover_mood(
        self,
        *,
        genre_ids: tuple[int, ...] = (),
        keyword_ids: tuple[int, ...] = (),
        year_from: int | None = None,
        year_to: int | None = None,
        countries: tuple[str, ...] = (),
        runtime_max: int | None = None,
        min_votes: int = 1000,
        sort_by: str = "popularity.desc",
        page: int = 1,
    ) -> list[TmdbMovie]:
        params: dict[str, Any] = {
            "sort_by": sort_by,
            "vote_count.gte": min_votes,
            "page": page,
        }
        if genre_ids:
            params["with_genres"] = ",".join(str(g) for g in genre_ids)
        if keyword_ids:
            params["with_keywords"] = ",".join(str(k) for k in keyword_ids)
        if year_from is not None:
            params["primary_release_date.gte"] = f"{year_from}-01-01"
        if year_to is not None:
            params["primary_release_date.lte"] = f"{year_to}-12-31"
        if countries:
            params["with_origin_country"] = "|".join(countries)
        if runtime_max is not None:
            params["with_runtime.lte"] = runtime_max
        return self._movies("/discover/movie", **params)


def fetch_details(
    tmdb: Tmdb,
    tmdb_ids: Iterable[int],
    *,
    on_error: Callable[[int, TmdbError], None] | None = None,
) -> dict[int, TmdbDetails]:
    """Fetch TMDB details concurrently; log and skip failures (or pass them to `on_error`)."""
    ids = list(dict.fromkeys(tmdb_ids))
    if not ids:
        return {}

    def fetch(tmdb_id: int) -> TmdbDetails | None:
        try:
            return tmdb.details(tmdb_id)
        except TmdbError as e:
            log.warning("TMDB details %s skipped: %s", tmdb_id, e)
            if on_error is not None:
                on_error(tmdb_id, e)
            return None

    with ThreadPoolExecutor(max_workers=min(META_WORKERS, len(ids))) as executor:
        return {detail.tmdb_id: detail for detail in executor.map(fetch, ids) if detail is not None}
