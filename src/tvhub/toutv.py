"""ICI TOU.TV film catalog from its public catalog API."""

import httpx

from .models import TouTvFilm

TOUTV_URL = "https://services.radio-canada.ca/ott/catalog/v2/toutv/category/film"
TOUTV_PAGE_SIZE = 60
TOUTV_TIMEOUT_S = 10.0


class TouTvError(Exception):
    pass


class TouTv:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            timeout=TOUTV_TIMEOUT_S, transport=transport, headers={"User-Agent": "Mozilla/5.0"}
        )

    def _fetch_page(self, page: int) -> tuple[list[TouTvFilm], int]:
        try:
            resp = self._client.get(
                TOUTV_URL,
                params={"device": "web", "pageNumber": page, "pageSize": TOUTV_PAGE_SIZE},
            )
        except httpx.TransportError as e:
            raise TouTvError(f"TOU.TV unreachable: {e}") from e
        if resp.status_code != 200:
            raise TouTvError(f"TOU.TV HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError as e:
            raise TouTvError(f"TOU.TV returned invalid JSON: {e}") from e
        try:
            items = body["content"][0]["items"]
            results = items["results"]
            total_pages = int(items["totalPages"])
        except (KeyError, IndexError, TypeError, ValueError) as e:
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
        return films, total_pages

    def fetch_films(self) -> list[TouTvFilm]:
        films, total_pages = self._fetch_page(1)
        for page in range(2, total_pages + 1):
            more, _ = self._fetch_page(page)
            films.extend(more)
        return films
