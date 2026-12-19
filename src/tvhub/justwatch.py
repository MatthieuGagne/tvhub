"""Streaming availability from the JustWatch GraphQL API (unofficial, no key)."""

from dataclasses import dataclass
from typing import Any

import httpx

from .models import SearchHit, StreamOffer

JW_URL = "https://apis.justwatch.com/graphql"
JW_TIMEOUT_S = 10.0
POSTER_BASE_URL = "https://images.justwatch.com"
POSTER_PROFILE = "s332"
POSTER_FORMAT = "jpg"
PLAYABLE_MONETIZATION = frozenset({"FLATRATE", "FREE", "ADS"})


@dataclass(frozen=True)
class JustWatchMatch:
    id: str


@dataclass(frozen=True)
class JustWatchDetails:
    genres: tuple[str, ...] = ()
    countries: tuple[str, ...] = ()
    imdb_score: float | None = None
    imdb_votes: int | None = None
    tmdb_score: float | None = None
    jw_score: float | None = None


@dataclass(frozen=True)
class JustWatchTitle:
    offers: list[StreamOffer]
    details: JustWatchDetails


def build_poster_url(path: str | None) -> str | None:
    if not path:
        return None
    return POSTER_BASE_URL + path.replace("{profile}", POSTER_PROFILE).replace("{format}", POSTER_FORMAT)

_SEARCH = """
query($c: Country!, $l: Language!, $q: String!) {
  popularTitles(country: $c, first: 10, filter: {searchQuery: $q, objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear posterUrl externalIds { tmdbId } }
      offers(country: $c, platform: WEB) {
        monetizationType standardWebURL package { clearName technicalName }
      }
    } } }
  }
}"""

_POPULAR = """
query($c: Country!, $l: Language!, $first: Int!, $offset: Int!) {
  popularTitles(country: $c, first: $first, offset: $offset, filter: {objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear posterUrl externalIds { tmdbId } }
      offers(country: $c, platform: WEB) {
        monetizationType standardWebURL package { clearName technicalName }
      }
    } } }
  }
}"""

_TITLE = """
query($id: ID!, $c: Country!, $l: Language!) {
  node(id: $id) { ... on Movie {
    offers(country: $c, platform: WEB) {
      monetizationType standardWebURL package { clearName technicalName }
    }
    content(country: $c, language: $l) {
      genres { translation(language: $l) }
      productionCountries
      scoring { imdbScore imdbVotes tmdbScore jwRating }
    }
  } }
}"""


def _match(node: dict[str, Any]) -> JustWatchMatch:
    return JustWatchMatch(id=node["id"])


def _playable_offers(raw_offers: list[dict[str, Any]] | None) -> list[StreamOffer]:
    result: list[StreamOffer] = []
    seen: set[tuple[str, str]] = set()
    for offer in raw_offers or []:
        if offer.get("monetizationType") not in PLAYABLE_MONETIZATION:
            continue
        package = offer.get("package") or {}
        key = (package.get("technicalName", ""), offer.get("standardWebURL", ""))
        if not all(key) or key in seen:
            continue
        seen.add(key)
        result.append(StreamOffer(service_id=key[0], service_name=package.get("clearName", key[0]), target_url=key[1]))
    return result


class JustWatchError(Exception):
    pass


class JustWatch:
    def __init__(self, country: str = "CA", language: str = "en", transport: httpx.BaseTransport | None = None) -> None:
        self.country = country
        self.language = language
        self._client = httpx.Client(timeout=JW_TIMEOUT_S, transport=transport)

    def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._client.post(JW_URL, json={"query": query, "variables": variables})
        except httpx.TransportError as e:
            raise JustWatchError(f"JustWatch unreachable: {e}") from e
        if resp.status_code != 200:
            raise JustWatchError(f"JustWatch HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError as e:
            raise JustWatchError(f"JustWatch returned invalid JSON: {e}") from e
        if body.get("errors"):
            raise JustWatchError("JustWatch: " + "; ".join(str(err.get("message")) for err in body["errors"]))
        return body.get("data") or {}

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> JustWatchMatch | None:
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": title})
        nodes = [edge["node"] for edge in (data.get("popularTitles") or {}).get("edges", [])]
        if tmdb_id is not None:
            wanted = str(tmdb_id)
            node = next(
                (n for n in nodes
                 if ((n.get("content") or {}).get("externalIds") or {}).get("tmdbId") == wanted),
                None,
            )
            return _match(node) if node is not None else None
        for node in nodes:
            content = node.get("content") or {}
            if (content.get("title") or "").casefold() == title.casefold() and content.get("originalReleaseYear") == year:
                return _match(node)
        return None

    def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        """Return each hit with its playable JustWatch offers."""
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": query})
        nodes = [edge["node"] for edge in (data.get("popularTitles") or {}).get("edges", [])]
        hits: list[tuple[SearchHit, tuple[StreamOffer, ...]]] = []
        for node in nodes:
            content = node.get("content") or {}
            raw_tmdb = ((content.get("externalIds") or {}).get("tmdbId"))
            if raw_tmdb in (None, ""):
                continue
            try:
                tmdb_id = int(raw_tmdb)
            except (TypeError, ValueError):
                continue
            node_offers = tuple(_playable_offers(node.get("offers")))
            hits.append((
                SearchHit(
                    title=content.get("title") or "",
                    year=content.get("originalReleaseYear"),
                    poster_url=build_poster_url(content.get("posterUrl")),
                    tmdb_id=tmdb_id,
                    justwatch_id=node["id"],
                ),
                node_offers,
            ))
        return hits

    def popular(self, first: int = 100, offset: int = 0) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        """Popular movies with their playable offers (JustWatch caps one page at 100)."""
        data = self._query(_POPULAR, {"c": self.country, "l": self.language, "first": first, "offset": offset})
        nodes = [edge["node"] for edge in (data.get("popularTitles") or {}).get("edges", [])]
        hits: list[tuple[SearchHit, tuple[StreamOffer, ...]]] = []
        for node in nodes:
            content = node.get("content") or {}
            raw_tmdb = ((content.get("externalIds") or {}).get("tmdbId"))
            if raw_tmdb in (None, ""):
                continue
            try:
                tmdb_id = int(raw_tmdb)
            except (TypeError, ValueError):
                continue
            hits.append((
                SearchHit(
                    title=content.get("title") or "",
                    year=content.get("originalReleaseYear"),
                    poster_url=build_poster_url(content.get("posterUrl")),
                    tmdb_id=tmdb_id,
                    justwatch_id=node["id"],
                ),
                tuple(_playable_offers(node.get("offers"))),
            ))
        return hits

    def title(self, jw_id: str) -> JustWatchTitle:
        """Playable offers plus genres, production countries (ISO codes) and scores (jw_score is 0..1)."""
        data = self._query(_TITLE, {"id": jw_id, "c": self.country, "l": self.language})
        node = data.get("node") or {}
        content = node.get("content") or {}
        scoring = content.get("scoring") or {}
        votes = scoring.get("imdbVotes")
        return JustWatchTitle(
            offers=_playable_offers(node.get("offers")),
            details=JustWatchDetails(
                genres=tuple(g["translation"] for g in content.get("genres") or [] if g.get("translation")),
                countries=tuple(content.get("productionCountries") or ()),
                imdb_score=scoring.get("imdbScore"),
                imdb_votes=int(votes) if votes is not None else None,
                tmdb_score=scoring.get("tmdbScore"),
                jw_score=scoring.get("jwRating"),
            ),
        )
