"""ICI TOU.TV film and series catalogs from its public catalog API."""

import httpx

from .models import TouTvKind, TouTvTitle
from .ratelimit import RateLimiter
from .tls import client_verify

TOUTV_URL = "https://services.radio-canada.ca/ott/catalog/v2/toutv/category"
TOUTV_KINDS: tuple[TouTvKind, ...] = ("film", "serie")
TOUTV_PAGE_SIZE = 60
TOUTV_TIMEOUT_S = 10.0
TOUTV_IMAGE_WIDTH = 320  # the card art is 16:9; the app shows it ~100 px wide


def _card_image(item: dict) -> str:
    """The card art URL at a fixed width; TOU.TV leaves the size as a `(_Size_)` placeholder."""
    images = item.get("images")
    card = images.get("card") if isinstance(images, dict) else None
    url = card.get("url") if isinstance(card, dict) else None
    if not isinstance(url, str) or not url:
        return ""
    return url.replace("(_Size_)", f"({TOUTV_IMAGE_WIDTH})")


class TouTvError(Exception):
    pass


class TouTv:
    def __init__(self, transport: httpx.BaseTransport | None = None, rate: float = 0.0) -> None:
        self._transport = transport
        self._limiter = RateLimiter(rate)

    def _fetch_page(self, client: httpx.Client, kind: TouTvKind, page: int) -> tuple[list[TouTvTitle], int]:
        self._limiter.acquire()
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
                    image_url=_card_image(item),
                )
            )
        return titles, total_pages

    def fetch_titles(self) -> list[TouTvTitle]:
        titles: list[TouTvTitle] = []
        with httpx.Client(
            timeout=TOUTV_TIMEOUT_S, transport=self._transport, headers={"User-Agent": "Mozilla/5.0"},
            verify=client_verify(self._transport),
        ) as client:
            for kind in TOUTV_KINDS:
                page_titles, total_pages = self._fetch_page(client, kind, 1)
                titles.extend(page_titles)
                for page in range(2, total_pages + 1):
                    more, _ = self._fetch_page(client, kind, page)
                    titles.extend(more)
        return titles
