"""Pluto TV: JustWatch links carry a page slug; the Roku app needs the 24-hex content id from that page."""

import re
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor

import httpx

from .models import StreamOffer
from .resolver import links_from_offers
from .tls import client_verify

PLUTO_MOVIE_URL = "https://pluto.tv/on-demand/movies/"
PLUTO_TIMEOUT_S = 10.0
_CONTENT_ID_RE = re.compile(r'"contentId":"([0-9a-f]{24})"')
_SEARCH_WINDOW = 4000  # the page's film record lists contentId shortly after its slug
_PREFETCH_WORKERS = 8


class Pluto:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._transport = transport
        self._ids: dict[str, str] = {}

    def content_id(self, slug: str) -> str | None:
        """Roku content id for a Pluto movie slug, or None when the page can't be read."""
        if slug in self._ids:
            return self._ids[slug]
        try:
            with httpx.Client(
                transport=self._transport, timeout=PLUTO_TIMEOUT_S, follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0"}, verify=client_verify(self._transport),
            ) as client:
                resp = client.get(PLUTO_MOVIE_URL + slug)
        except httpx.TransportError:
            return None
        if resp.status_code != 200:
            return None
        anchor = resp.text.find(f'"slug":"{slug}"')
        if anchor < 0:
            return None
        m = _CONTENT_ID_RE.search(resp.text, anchor, anchor + _SEARCH_WINDOW)
        if m is None:
            return None
        self._ids[slug] = m.group(1)
        return m.group(1)

    def prefetch(self, slugs: Iterable[str]) -> None:
        """Look up uncached slugs concurrently, so a page of results costs about one request."""
        todo = {s for s in slugs if s not in self._ids}
        if len(todo) <= 1:
            for slug in todo:
                self.content_id(slug)
            return
        with ThreadPoolExecutor(max_workers=min(_PREFETCH_WORKERS, len(todo))) as pool:
            list(pool.map(self.content_id, todo))

    def offer_links(self, offers: list[StreamOffer], subscribed: Sequence[str]) -> dict[str, tuple[str, str]]:
        """Deep links from JustWatch offers, Pluto's page slug swapped for its Roku content id (or dropped)."""
        links = links_from_offers(offers)
        if "pluto" in links:
            slug, media_type = links.pop("pluto")
            if "pluto" in subscribed and (content_id := self.content_id(slug)) is not None:
                links["pluto"] = (content_id, media_type)
        return links
