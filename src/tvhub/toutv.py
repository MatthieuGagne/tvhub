"""ICI TOU.TV film and series catalogs from its public catalog API."""

import httpx

from .models import TouTvKind, TouTvTitle

TOUTV_URL = "https://services.radio-canada.ca/ott/catalog/v2/toutv/category"
TOUTV_KINDS: tuple[TouTvKind, ...] = ("film", "serie")
TOUTV_PAGE_SIZE = 60
TOUTV_TIMEOUT_S = 10.0


class TouTvError(Exception):
    pass


class TouTv:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport

    def _fetch_page(self, client: httpx.Client, kind: TouTvKind, page: int) -> tuple[list[TouTvTitle], int]:
        try:
            resp = client.get(
                f"{TOUTV_URL}/{kind}",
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
        titles: list[TouTvTitle] = []
        for item in results:
            try:
                slug = str(item["url"]).strip("/")
                key = str(item["key"])
                title = str(item["title"])
            except (KeyError, TypeError) as e:
                raise TouTvError(f"TOU.TV catalog entry is malformed: {e}") from e
            if not slug or not key or not title:
                continue
            titles.append(
                TouTvTitle(
                    kind=kind,
                    slug=slug,
                    key=key,
                    title=title,
                    info=str(item.get("infoTitle") or ""),
                    tier=str(item.get("tier") or ""),
                )
            )
        return titles, total_pages

    def fetch_titles(self) -> list[TouTvTitle]:
        titles: list[TouTvTitle] = []
        with httpx.Client(
            timeout=TOUTV_TIMEOUT_S, transport=self._transport, headers={"User-Agent": "Mozilla/5.0"}
        ) as client:
            for kind in TOUTV_KINDS:
                page_titles, total_pages = self._fetch_page(client, kind, 1)
                titles.extend(page_titles)
                for page in range(2, total_pages + 1):
                    more, _ = self._fetch_page(client, kind, page)
                    titles.extend(more)
        return titles
