import json
from pathlib import Path

import httpx
import pytest

from tvhub.models import TouTvTitle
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
    def __init__(
        self,
        pages: dict[tuple[str, int], dict] | None = None,
        *,
        status: int = 200,
        fail: set[tuple[str, int]] | None = None,
    ) -> None:
        self.pages = pages or {}
        self.status = status
        self.fail = fail or set()
        self.requests: list[tuple[str, dict[str, str]]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        kind = request.url.path.rsplit("/", 1)[-1]
        params = dict(request.url.params)
        self.requests.append((kind, params))
        page = int(params.get("pageNumber", "1"))
        if (kind, page) in self.fail:
            return httpx.Response(500)
        body = self.pages.get((kind, page), page_body([], total_pages=1, page_number=page))
        return httpx.Response(self.status, json=body)


def make(api: FakeTouTvApi) -> TouTv:
    return TouTv(transport=httpx.MockTransport(api.handle))


FILM_FIXTURE = [
    TouTvTitle(
        kind="film",
        slug="calamity-une-enfance-de-martha-jane-cannary",
        key="2424973317",
        title="Calamity, une enfance de Martha Jane Cannary",
        info="Animation | 82 min",
        tier="Member",
    ),
    TouTvTitle(
        kind="film",
        slug="tootsie",
        key="2424982893",
        title="Tootsie",
        info="Drame | 117 min",
        tier="Premium",
    ),
    TouTvTitle(
        kind="film",
        slug="la-belle-epoque",
        key="2424972475",
        title="La belle époque",
        info="Comédie et humour | 115 min",
        tier="Member",
    ),
    TouTvTitle(
        kind="film",
        slug="docteur",
        key="2424973160",
        title="Docteur?",
        info="Comédie et humour | 89 min",
        tier="Member",
    ),
    TouTvTitle(
        kind="film",
        slug="l-auberge-espagnole",
        key="2424983521",
        title="L'auberge espagnole",
        info="Comédie et humour | 117 min",
        tier="Premium",
    ),
]

ANTIGANG = TouTvTitle(
    kind="serie",
    slug="antigang",
    key="2424975838",
    title="Antigang",
    info="Crime et police | 2 saisons",
    tier="Member",
)


def test_fetch_titles_parses_real_film_fixture_and_series_and_stops_at_total_pages() -> None:
    first_page = json.loads((FIXTURES / "toutv_page1.json").read_text(encoding="utf-8"))
    api = FakeTouTvApi(
        {
            ("film", 1): first_page,
            ("serie", 1): page_body(
                [entry("Antigang", "antigang", "2424975838", "Crime et police | 2 saisons")],
                total_pages=1,
                page_number=1,
            ),
        }
    )
    titles = make(api).fetch_titles()
    assert titles == FILM_FIXTURE + [ANTIGANG]
    # The fixture says totalPages=5 for films; pages 2..5 are fetched and page 6 is not.
    assert api.requests == [
        ("film", {"device": "web", "pageNumber": str(n), "pageSize": "60"}) for n in range(1, 6)
    ] + [("serie", {"device": "web", "pageNumber": "1", "pageSize": "60"})]


def test_card_art_is_sized_and_missing_art_is_empty() -> None:
    art = entry("Juste Xavier", "juste-xavier", "1", "Comédie | 99 min")
    art["images"] = {"card": {"url": "https://images.tou.tv/x.jpg?impolicy=ott&im=Resize=(_Size_)"}}
    bare = entry("Sans image", "sans-image", "2", "Drame | 90 min")
    api = FakeTouTvApi({("film", 1): page_body([art, bare], total_pages=1, page_number=1)})
    films = [t for t in make(api).fetch_titles() if t.kind == "film"]
    assert [t.image_url for t in films] == ["https://images.tou.tv/x.jpg?impolicy=ott&im=Resize=(320)", ""]


def test_requests_hit_the_category_endpoint() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url.copy_with(query=None)))
        return httpx.Response(200, json=page_body([], total_pages=1, page_number=1))

    TouTv(transport=httpx.MockTransport(handle)).fetch_titles()
    assert seen == [f"{TOUTV_URL}/film", f"{TOUTV_URL}/serie"]


def test_fetch_titles_combines_multiple_pages_for_both_kinds() -> None:
    api = FakeTouTvApi(
        {
            ("film", 1): page_body(
                [entry("Tootsie", "tootsie", "2424982893", "Drame | 117 min", "Premium")],
                total_pages=2,
                page_number=1,
            ),
            ("film", 2): page_body(
                [entry("Docteur?", "docteur", "2424973160", "Comédie et humour | 89 min")],
                total_pages=2,
                page_number=2,
            ),
            ("serie", 1): page_body(
                [entry("Antigang", "antigang", "2424975838", "Crime et police | 2 saisons")],
                total_pages=2,
                page_number=1,
            ),
            ("serie", 2): page_body(
                [entry("Les Invincibles", "les-invincibles", "2424900001", "Comédie | 3 saisons")],
                total_pages=2,
                page_number=2,
            ),
        }
    )
    titles = make(api).fetch_titles()
    assert [(t.kind, t.slug) for t in titles] == [
        ("film", "tootsie"),
        ("film", "docteur"),
        ("serie", "antigang"),
        ("serie", "les-invincibles"),
    ]
    assert len(api.requests) == 4


def test_second_page_failure_raises() -> None:
    api = FakeTouTvApi(
        {
            ("film", 1): page_body(
                [entry("Tootsie", "tootsie", "2424982893", "Drame | 117 min")],
                total_pages=2,
                page_number=1,
            )
        },
        fail={("film", 2)},
    )
    with pytest.raises(TouTvError, match="500"):
        make(api).fetch_titles()
    assert len(api.requests) == 2


def test_invalid_json_raises() -> None:
    def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json", headers={"content-type": "application/json"})

    with pytest.raises(TouTvError, match="invalid JSON"):
        TouTv(transport=httpx.MockTransport(invalid)).fetch_titles()


def test_unexpected_shape_raises() -> None:
    site = FakeTouTvApi({("film", 1): {"title": "Films"}, ("serie", 1): {"title": "Séries"}})
    with pytest.raises(TouTvError, match="malformed"):
        make(site).fetch_titles()


def test_malformed_entry_raises() -> None:
    site = FakeTouTvApi(
        {("film", 1): page_body([{"title": "No slug"}], total_pages=1, page_number=1)}
    )
    with pytest.raises(TouTvError, match="entry"):
        make(site).fetch_titles()


def test_http_error_raises() -> None:
    site = FakeTouTvApi(status=503)
    with pytest.raises(TouTvError, match="503"):
        make(site).fetch_titles()


def test_unreachable_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(TouTvError, match="unreachable"):
        TouTv(transport=httpx.MockTransport(down)).fetch_titles()
