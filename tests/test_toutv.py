import json
from pathlib import Path

import httpx
import pytest

from tvhub.models import TouTvFilm
from tvhub.toutv import TOUTV_URL, TouTv, TouTvError

FIXTURES = Path(__file__).parent / "fixtures"


def page_body(results: list[dict], *, total_pages: int, page_number: int) -> dict:
    return {
        "title": "Films",
        "content": [
            {
                "items": {
                    "totalPages": total_pages,
                    "totalRecords": len(results),
                    "pageNumber": page_number,
                    "pageSize": 60,
                    "results": results,
                }
            }
        ],
    }


def entry(title: str, slug: str, key: str, info: str, tier: str = "Member") -> dict:
    return {"title": title, "url": slug, "key": key, "infoTitle": info, "tier": tier}


class FakeTouTvApi:
    def __init__(self, pages: dict[int, dict] | None = None, status: int = 200) -> None:
        self.pages = pages or {}
        self.status = status
        self.requests: list[tuple[str, dict[str, str]]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.requests.append((str(request.url.copy_with(query=None)), params))
        page = int(params.get("pageNumber", "1"))
        return httpx.Response(self.status, json=self.pages.get(page, page_body([], total_pages=1, page_number=page)))


def make(api: FakeTouTvApi) -> TouTv:
    return TouTv(transport=httpx.MockTransport(api.handle))


FIXTURE_FILMS = [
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


def test_fetch_films_parses_trimmed_real_api_fixture_and_stops_at_total_pages() -> None:
    first_page = json.loads((FIXTURES / "toutv_page1.json").read_text(encoding="utf-8"))
    api = FakeTouTvApi({1: first_page})
    films = make(api).fetch_films()
    assert films == FIXTURE_FILMS
    # The fixture says totalPages=5; pages 2..5 are fetched (empty in the fake) and page 6 is not.
    assert [params for _, params in api.requests] == [
        {"device": "web", "pageNumber": str(n), "pageSize": "60"} for n in range(1, 6)
    ]
    assert {url for url, _ in api.requests} == {TOUTV_URL}


def test_fetch_films_combines_multiple_pages_in_order() -> None:
    api = FakeTouTvApi(
        {
            1: page_body(
                [
                    entry("Calamity, une enfance de Martha Jane Cannary", "calamity-une-enfance-de-martha-jane-cannary",
                          "2424973317", "Animation | 82 min"),
                    entry("Tootsie", "tootsie", "2424982893", "Drame | 117 min", "Premium"),
                ],
                total_pages=2,
                page_number=1,
            ),
            2: page_body(
                [
                    entry("La belle époque", "la-belle-epoque", "2424972475", "Comédie et humour | 115 min"),
                    entry("Docteur?", "docteur", "2424973160", "Comédie et humour | 89 min"),
                ],
                total_pages=2,
                page_number=2,
            ),
        }
    )
    films = make(api).fetch_films()
    assert [f.slug for f in films] == [
        "calamity-une-enfance-de-martha-jane-cannary",
        "tootsie",
        "la-belle-epoque",
        "docteur",
    ]
    assert len(api.requests) == 2


def test_second_page_failure_raises() -> None:
    class FailingSecondPage(FakeTouTvApi):
        def handle(self, request: httpx.Request) -> httpx.Response:
            params = dict(request.url.params)
            self.requests.append((str(request.url.copy_with(query=None)), params))
            if params["pageNumber"] == "2":
                return httpx.Response(500)
            return httpx.Response(
                200, json=page_body([entry("Tootsie", "tootsie", "2424982893", "Drame | 117 min")], total_pages=2, page_number=1)
            )

    api = FailingSecondPage()
    with pytest.raises(TouTvError, match="500"):
        make(api).fetch_films()
    assert len(api.requests) == 2


def test_invalid_json_raises() -> None:
    def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json", headers={"content-type": "application/json"})

    with pytest.raises(TouTvError, match="invalid JSON"):
        TouTv(transport=httpx.MockTransport(invalid)).fetch_films()


def test_unexpected_shape_raises() -> None:
    site = FakeTouTvApi({1: {"title": "Films"}})
    with pytest.raises(TouTvError, match="malformed"):
        make(site).fetch_films()


def test_malformed_entry_raises() -> None:
    site = FakeTouTvApi({1: page_body([{"title": "No slug"}], total_pages=1, page_number=1)})
    with pytest.raises(TouTvError, match="entry"):
        make(site).fetch_films()


def test_http_error_raises() -> None:
    site = FakeTouTvApi(status=503)
    with pytest.raises(TouTvError, match="503"):
        make(site).fetch_films()


def test_unreachable_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(TouTvError, match="unreachable"):
        TouTv(transport=httpx.MockTransport(down)).fetch_films()
