from pathlib import Path

import httpx
import pytest

from tvhub.models import TouTvFilm
from tvhub.toutv import TouTv, TouTvError

FIXTURES = Path(__file__).parent / "fixtures"
CATALOG_URL = "https://ici.tou.tv/categorie/film"


class FakeTouTvSite:
    def __init__(self, body: str = "", status: int = 200) -> None:
        self.body = body
        self.status = status
        self.requests: list[tuple[str, str]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, str(request.url)))
        return httpx.Response(self.status, text=self.body, headers={"content-type": "text/html"})


def make(site: FakeTouTvSite) -> TouTv:
    return TouTv(transport=httpx.MockTransport(site.handle))


def test_fetch_films_parses_trimmed_real_fixture() -> None:
    site = FakeTouTvSite((FIXTURES / "toutv_films.html").read_text(encoding="utf-8"))
    films = make(site).fetch_films()
    assert films == [
        TouTvFilm(
            slug="calamity-une-enfance-de-martha-jane-cannary",
            key="2424973317",
            title="Calamity, une enfance de Martha Jane Cannary",
            info="Animation | 82 min",
            tier="Member",
        ),
        TouTvFilm(
            slug="tootsie",
            key="2424982893",
            title="Tootsie",
            info="Drame | 117 min",
            tier="Premium",
        ),
        TouTvFilm(
            slug="la-belle-epoque",
            key="2424972475",
            title="La belle époque",
            info="Comédie et humour | 115 min",
            tier="Member",
        ),
        TouTvFilm(
            slug="docteur",
            key="2424973160",
            title="Docteur?",
            info="Comédie et humour | 89 min",
            tier="Member",
        ),
        TouTvFilm(
            slug="l-auberge-espagnole",
            key="2424983521",
            title="L'auberge espagnole",
            info="Comédie et humour | 117 min",
            tier="Premium",
        ),
    ]
    # Only the public category page is requested: its inline data holds the first 50 films.
    assert site.requests == [("GET", CATALOG_URL)]


def test_missing_catalog_data_raises() -> None:
    with pytest.raises(TouTvError, match="catalog"):
        make(FakeTouTvSite("<html><body>no next data</body></html>")).fetch_films()


def test_invalid_json_raises() -> None:
    site = FakeTouTvSite('<script id="__NEXT_DATA__" type="application/json">{not json</script>')
    with pytest.raises(TouTvError, match="malformed"):
        make(site).fetch_films()


def test_unexpected_shape_raises() -> None:
    site = FakeTouTvSite(
        '<script id="__NEXT_DATA__" type="application/json">{"props": {"pageProps": {}}}</script>'
    )
    with pytest.raises(TouTvError, match="malformed"):
        make(site).fetch_films()


def test_malformed_entry_raises() -> None:
    data = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props": {"pageProps": {"data": {"content": [{"items": {"results": [{"title": "No slug"}]}}]}}}}'
        "</script>"
    )
    with pytest.raises(TouTvError, match="entry"):
        make(FakeTouTvSite(data)).fetch_films()


def test_http_error_raises() -> None:
    site = FakeTouTvSite(status=503)
    with pytest.raises(TouTvError, match="503"):
        make(site).fetch_films()


def test_unreachable_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(TouTvError, match="unreachable"):
        TouTv(transport=httpx.MockTransport(down)).fetch_films()
