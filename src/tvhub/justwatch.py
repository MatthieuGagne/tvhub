"""Streaming availability from the JustWatch GraphQL API (unofficial, no key)."""

from typing import Any

import httpx

from .models import StreamOffer

JW_URL = "https://apis.justwatch.com/graphql"
JW_TIMEOUT_S = 10.0
PLAYABLE_MONETIZATION = frozenset({"FLATRATE", "FREE", "ADS"})

_SEARCH = """
query($c: Country!, $l: Language!, $q: String!) {
  popularTitles(country: $c, first: 10, filter: {searchQuery: $q, objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear externalIds { tmdbId } }
    } } }
  }
}"""

_OFFERS = """
query($id: ID!, $c: Country!) {
  node(id: $id) { ... on Movie {
    offers(country: $c, platform: WEB) {
      monetizationType standardWebURL package { clearName technicalName }
    }
  } }
}"""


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

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> str | None:
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": title})
        nodes = [edge["node"] for edge in (data.get("popularTitles") or {}).get("edges", [])]
        if tmdb_id is not None:
            wanted = str(tmdb_id)
            return next(
                (n["id"] for n in nodes
                 if ((n.get("content") or {}).get("externalIds") or {}).get("tmdbId") == wanted),
                None,
            )
        for node in nodes:
            content = node.get("content") or {}
            if (content.get("title") or "").casefold() == title.casefold() and content.get("originalReleaseYear") == year:
                return node["id"]
        return None

    def offers(self, jw_id: str) -> list[StreamOffer]:
        data = self._query(_OFFERS, {"id": jw_id, "c": self.country})
        node = data.get("node") or {}
        result: list[StreamOffer] = []
        seen: set[tuple[str, str]] = set()
        for offer in node.get("offers") or []:
            if offer.get("monetizationType") not in PLAYABLE_MONETIZATION:
                continue
            package = offer.get("package") or {}
            key = (package.get("technicalName", ""), offer.get("standardWebURL", ""))
            if not all(key) or key in seen:
                continue
            seen.add(key)
            result.append(StreamOffer(service_id=key[0], service_name=package.get("clearName", key[0]), target_url=key[1]))
        return result
