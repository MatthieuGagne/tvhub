"""Streaming availability from the JustWatch GraphQL API (unofficial, no key)."""

from dataclasses import dataclass, field
from typing import Any

import httpx

from .models import RentalKind, RentalOffer, SearchHit, StreamOffer
from .ratelimit import RateLimiter
from .resolver import is_hidden_package
from .tls import client_verify

JW_URL = "https://apis.justwatch.com/graphql"
JW_TIMEOUT_S = 10.0
POSTER_BASE_URL = "https://images.justwatch.com"
POSTER_PROFILE = "s332"
POSTER_FORMAT = "jpg"
PLAYABLE_MONETIZATION = frozenset({"FLATRATE", "FREE", "ADS"})
RENTAL_MONETIZATION: dict[str, RentalKind] = {"RENT": "rent", "BUY": "buy"}
FRENCH = "fr"
# JustWatch's presentationType for each quality, lowest first; others (e.g. "CANVAS") are dropped.
QUALITIES = ("SD", "HD", "_4K")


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
    rentals: list[RentalOffer] = field(default_factory=list)


def build_poster_url(path: str | None) -> str | None:
    if not path:
        return None
    return POSTER_BASE_URL + path.replace("{profile}", POSTER_PROFILE).replace("{format}", POSTER_FORMAT)

_SEARCH = """
query($c: Country!, $l: Language!, $q: String!, $first: Int!, $after: String) {
  popularTitles(country: $c, first: $first, after: $after, filter: {searchQuery: $q, objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear posterUrl externalIds { tmdbId } }
      offers(country: $c, platform: WEB) {
        monetizationType standardWebURL audioLanguages availableToTime package { clearName technicalName }
      }
    } } }
    pageInfo { hasNextPage endCursor }
  }
}"""

_TITLE = """
query($id: ID!, $c: Country!, $l: Language!) {
  node(id: $id) { ... on Movie {
    offers(country: $c, platform: WEB) {
      monetizationType standardWebURL audioLanguages presentationType retailPrice(language: $l) retailPriceValue
      availableToTime package { clearName technicalName }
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


def _french(offer: dict[str, Any]) -> bool:
    return FRENCH in (offer.get("audioLanguages") or ())


def _ends(offers: list[dict[str, Any]]) -> str | None:
    """The latest end date among a package's grouped offers, or None when any has none (open-ended)."""
    ends = [o.get("availableToTime") for o in offers]
    if not ends or any(e is None for e in ends):
        return None
    return max(ends)[:10]


def _playable_offers(raw_offers: list[dict[str, Any]] | None) -> list[StreamOffer]:
    """One offer per (package, URL); French audio if any of its qualities has it."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for offer in raw_offers or []:
        if offer.get("monetizationType") not in PLAYABLE_MONETIZATION:
            continue
        key = ((offer.get("package") or {}).get("technicalName", ""), offer.get("standardWebURL", ""))
        if all(key):
            groups.setdefault(key, []).append(offer)
    return [
        StreamOffer(
            service_id=package_id, service_name=offers[0]["package"].get("clearName", package_id), target_url=url,
            french_audio=any(map(_french, offers)), available_to=_ends(offers),
        )
        for (package_id, url), offers in groups.items()
    ]


def _rental_offers(raw_offers: list[dict[str, Any]] | None) -> list[RentalOffer]:
    """One row per (store, rent/buy): its lowest price, its qualities and VF; cheapest first.

    JustWatch's own stores are left out, like its channels in where-to-watch.
    """
    groups: dict[tuple[str, RentalKind], list[dict[str, Any]]] = {}
    for offer in raw_offers or []:
        kind = RENTAL_MONETIZATION.get(offer.get("monetizationType") or "")
        package_id = (offer.get("package") or {}).get("technicalName")
        if kind is None or not package_id or is_hidden_package(package_id):
            continue
        if offer.get("retailPriceValue") is None or not offer.get("retailPrice"):
            continue
        groups.setdefault((package_id, kind), []).append(offer)
    rows: list[tuple[float, RentalOffer]] = []
    for (package_id, kind), offers in groups.items():
        cheapest = min(offers, key=lambda o: o["retailPriceValue"])
        present = {o.get("presentationType") for o in offers}
        rows.append((cheapest["retailPriceValue"], RentalOffer(
            service_id=package_id,
            service_name=(cheapest.get("package") or {}).get("clearName") or package_id,
            kind=kind,
            price=cheapest["retailPrice"],
            qualities=tuple(q.removeprefix("_") for q in QUALITIES if q in present),
            vf=any(map(_french, offers)),
            url=cheapest.get("standardWebURL") or next((o["standardWebURL"] for o in offers if o.get("standardWebURL")), None),
        )))
    rows.sort(key=lambda row: (row[0], row[1].kind != "rent", row[1].service_name))
    return [rental for _, rental in rows]


class JustWatchError(Exception):
    pass


class JustWatch:
    def __init__(
        self,
        country: str = "CA",
        language: str = "en",
        transport: httpx.BaseTransport | None = None,
        rate: float = 0.0,
    ) -> None:
        self.country = country
        self.language = language
        self._client = httpx.Client(
            timeout=JW_TIMEOUT_S, transport=transport, verify=client_verify(transport),
        )
        self._limiter = RateLimiter(rate)

    def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self._limiter.acquire()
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
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": title, "first": 10, "after": None})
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
        """Return each hit with its playable JustWatch offers (first page, first=10)."""
        hits, _, _ = self.search_paged(query, first=10)
        return hits

    def search_paged(
        self, query: str, first: int = 30, after: str | None = None
    ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
        """Return (hits, has_more, end_cursor) for one page of JustWatch results."""
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": query, "first": first, "after": after})
        titles = data.get("popularTitles") or {}
        nodes = [edge["node"] for edge in titles.get("edges", [])]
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
        page_info = titles.get("pageInfo") or {}
        return hits, bool(page_info.get("hasNextPage")), page_info.get("endCursor")

    def title(self, jw_id: str) -> JustWatchTitle:
        """Playable offers, rent/buy offers, genres, production countries (ISO codes) and scores (jw_score is 0..1)."""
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
            rentals=_rental_offers(node.get("offers")),
        )
