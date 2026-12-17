"""ICI TOU.TV film catalog from the public category page's Next.js data."""

import json
import re

import httpx

from .models import TouTvFilm

TOUTV_URL = "https://ici.tou.tv/categorie/film"
TOUTV_TIMEOUT_S = 10.0
_NEXT_DATA = re.compile(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)


class TouTvError(Exception):
    pass


class TouTv:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            timeout=TOUTV_TIMEOUT_S, transport=transport, headers={"User-Agent": "Mozilla/5.0"}
        )

    def fetch_films(self) -> list[TouTvFilm]:
        """Return the films on the first catalog page (50 of ~263; see module note in tests).

        The page's inline __NEXT_DATA__ only contains page 1 (50 films). Later pages are loaded
        client-side from the platform catalog API, which rejected unauthenticated requests, and
        the page and Next.js data route both ignore ?page=N. So this returns the public first page.
        """
        try:
            resp = self._client.get(TOUTV_URL)
        except httpx.TransportError as e:
            raise TouTvError(f"TOU.TV unreachable: {e}") from e
        if resp.status_code != 200:
            raise TouTvError(f"TOU.TV HTTP {resp.status_code}")
        match = _NEXT_DATA.search(resp.text)
        if match is None:
            raise TouTvError("TOU.TV page has no catalog data")
        try:
            data = json.loads(match.group(1))
        except ValueError as e:
            raise TouTvError(f"TOU.TV catalog data is malformed: {e}") from e
        try:
            results = data["props"]["pageProps"]["data"]["content"][0]["items"]["results"]
        except (KeyError, IndexError, TypeError) as e:
            raise TouTvError(f"TOU.TV catalog data is malformed: {e}") from e
        if not isinstance(results, list):
            raise TouTvError("TOU.TV catalog data is malformed: results is not a list")
        films: list[TouTvFilm] = []
        for item in results:
            try:
                slug = str(item["url"]).strip("/")
                key = str(item["key"])
                title = str(item["title"])
            except (KeyError, TypeError) as e:
                raise TouTvError(f"TOU.TV catalog entry is malformed: {e}") from e
            if not slug or not key or not title:
                continue
            films.append(
                TouTvFilm(
                    slug=slug,
                    key=key,
                    title=title,
                    info=str(item.get("infoTitle") or ""),
                    tier=str(item.get("tier") or ""),
                )
            )
        return films
