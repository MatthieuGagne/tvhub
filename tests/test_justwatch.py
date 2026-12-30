import json
from pathlib import Path

import httpx
import pytest

from tvhub.justwatch import JustWatch, JustWatchDetails, JustWatchError, JustWatchMatch, JustWatchTitle, build_poster_url
from tvhub.models import RentalOffer, SearchHit, StreamOffer

FIXTURES = Path(__file__).parent / "fixtures"

SEARCH = {
    "data": {"popularTitles": {"edges": [
        {"node": {"id": "tm1538012", "content": {"title": "The Christmas Charade", "originalReleaseYear": 2024,
                                                 "externalIds": {"tmdbId": "1359867"}}}},
        {"node": {"id": "tm28600", "content": {"title": "Charade", "originalReleaseYear": 1963,
                                               "posterUrl": "/poster/242552339/{profile}/charade.{format}",
                                               "externalIds": {"tmdbId": "4808"}}}},
        {"node": {"id": "tm999", "content": {"title": "Charade", "originalReleaseYear": 2002,
                                             "posterUrl": None,
                                             "externalIds": {"tmdbId": None}}}},
    ]}}
}
OFFERS = {
    "data": {"node": {"offers": [
        {"monetizationType": "ADS", "standardWebURL": "https://tubitv.com/movies/682992",
         "package": {"clearName": "Tubi TV", "technicalName": "tubitv"}},
        {"monetizationType": "BUY", "standardWebURL": "https://app.primevideo.com/detail?gti=amzn1.dv.gti.5ab8",
         "package": {"clearName": "Amazon Video", "technicalName": "amazon"}},
        {"monetizationType": "FLATRATE", "standardWebURL": "https://app.primevideo.com/detail?gti=amzn1.dv.gti.30b6",
         "package": {"clearName": "Amazon Prime Video", "technicalName": "amazonprimevideo"}},
        {"monetizationType": "FREE", "standardWebURL": "https://www.hoopladigital.com/title/11490644",
         "package": {"clearName": "Hoopla", "technicalName": "hoopla"}},
        {"monetizationType": "FREE", "standardWebURL": "https://www.hoopladigital.com/title/11490644",
         "package": {"clearName": "Hoopla", "technicalName": "hoopla"}},
    ]}}
}


class FakeJustWatchApi:
    def __init__(self, responses: list[dict] | None = None, status: int = 200) -> None:
        self.responses = responses or []
        self.status = status
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        return httpx.Response(self.status, json=self.responses.pop(0) if self.responses else {})


def make(api: FakeJustWatchApi) -> JustWatch:
    return JustWatch(country="CA", transport=httpx.MockTransport(api.handle))


POSTER = "https://images.justwatch.com/poster/242552339/s332/charade.jpg"


def test_title_parses_genres_countries_and_scores_with_offers() -> None:
    api = FakeJustWatchApi([{"data": {"node": {"offers": [], "content": {
        "genres": [{"translation": "Crime"}, {"translation": "Mystery & Thriller"}],
        "productionCountries": ["GB", "US"],
        "scoring": {"imdbScore": 8.8, "imdbVotes": 2899103.0, "tmdbScore": 8.373, "jwRating": 0.97},
    }}}}])
    assert make(api).title("tm92641") == JustWatchTitle([], JustWatchDetails(
        ("Crime", "Mystery & Thriller"), ("GB", "US"), 8.8, 2899103, 8.373, 0.97
    ))
    assert api.requests[0]["variables"] == {"id": "tm92641", "c": "CA", "l": "en"}


def test_title_of_bare_node_has_empty_details() -> None:
    api = FakeJustWatchApi([{"data": {"node": {"content": {"genres": None, "scoring": None}}}}])
    assert make(api).title("tm1").details == JustWatchDetails()


def test_find_id_by_tmdb() -> None:
    api = FakeJustWatchApi([SEARCH])
    assert make(api).find_id("Charade", 1963, 4808) == JustWatchMatch("tm28600")
    variables = api.requests[0]["variables"]
    assert variables["q"] == "Charade" and variables["c"] == "CA"


def test_search_parses_charade_fixture() -> None:
    data = json.loads((FIXTURES / "jw_search_charade.json").read_text(encoding="utf-8"))
    api = FakeJustWatchApi([data])
    results = make(api).search("charade")
    assert api.requests[0]["variables"] == {"c": "CA", "l": "en", "q": "charade", "first": 10, "after": None}
    assert results == [
        (SearchHit("Charade", 1963, "https://images.justwatch.com/poster/302748328/s332/charade.jpg", 4808, "tm28600"), ()),
        (SearchHit("The Christmas Charade", 2024,
                   "https://images.justwatch.com/poster/321536699/s332/the-christmas-charade.jpg", 1359867, "tm1538012"), ()),
        (SearchHit("Somebody Killed Her Husband", 1978,
                   "https://images.justwatch.com/poster/154276936/s332/somebody-killed-her-husband.jpg", 120520, "tm15853"), ()),
    ]


def test_search_reads_inline_playable_offers() -> None:
    search = {"data": {"popularTitles": {"edges": [
        {"node": {"id": "tm1", "content": {"title": "Tootsie", "originalReleaseYear": 1982,
                                           "posterUrl": None, "externalIds": {"tmdbId": "10661"}},
                  "offers": [
                      {"monetizationType": "FLATRATE", "standardWebURL": "https://tubitv.com/movies/1",
                       "package": {"clearName": "Tubi TV", "technicalName": "tubitv"}},
                      {"monetizationType": "FLATRATE", "standardWebURL": "https://tubitv.com/movies/1",
                       "package": {"clearName": "Tubi TV", "technicalName": "tubitv"}},
                      {"monetizationType": "BUY", "standardWebURL": "https://www.crave.ca/en/movie/1",
                       "package": {"clearName": "Crave", "technicalName": "crave"}},
                      {"monetizationType": "ADS", "standardWebURL": "https://app.primevideo.com/detail?gti=x",
                       "package": {"clearName": "Amazon Prime Video", "technicalName": "amazonprimevideo"}},
                  ]}},
    ]}}}
    results = make(FakeJustWatchApi([search])).search("tootsie")
    assert results == [(
        SearchHit("Tootsie", 1982, None, 10661, "tm1"),
        (
            StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
            StreamOffer("amazonprimevideo", "Amazon Prime Video", "https://app.primevideo.com/detail?gti=x"),
        ),
    )]


def test_search_sets_offer_available_to() -> None:
    search = {"data": {"popularTitles": {"edges": [
        {"node": {"id": "tm1", "content": {"title": "Tootsie", "originalReleaseYear": 1982,
                                           "posterUrl": None, "externalIds": {"tmdbId": "10661"}},
                  "offers": [
                      {"monetizationType": "FLATRATE", "standardWebURL": "https://crave.ca/movie/1",
                       "package": {"clearName": "Crave", "technicalName": "crave"},
                       "availableToTime": "2027-01-31T04:59:59Z"},
                  ]}},
    ]}}}
    results = make(FakeJustWatchApi([search])).search("tootsie")
    assert results[0][1] == (
        StreamOffer("crave", "Crave", "https://crave.ca/movie/1", available_to="2027-01-31"),
    )


def test_search_drops_results_without_tmdb_id() -> None:
    search = {"data": {"popularTitles": {"edges": [
        {"node": {"id": "tm0", "content": {"title": "No External", "originalReleaseYear": 2001,
                                           "posterUrl": None, "externalIds": {}}}},
        {"node": {"id": "tm1", "content": {"title": "Null Tmdb", "originalReleaseYear": 2002,
                                           "posterUrl": None, "externalIds": {"tmdbId": None}}}},
        {"node": {"id": "tm3", "content": {"title": "Bad Tmdb", "originalReleaseYear": 2003,
                                           "posterUrl": None, "externalIds": {"tmdbId": "not-a-number"}}}},
        {"node": {"id": "tm2", "content": {"title": "Valid", "originalReleaseYear": None,
                                           "posterUrl": None, "externalIds": {"tmdbId": 4808}}}},
    ]}}}
    results = make(FakeJustWatchApi([search])).search("x")
    assert results == [(SearchHit("Valid", None, None, 4808, "tm2"), ())]


def test_build_poster_url_substitutes_placeholders() -> None:
    assert build_poster_url("/poster/242552339/{profile}/charade.{format}") == POSTER
    assert build_poster_url(None) is None


def test_find_id_tmdb_mismatch_returns_none() -> None:
    assert make(FakeJustWatchApi([SEARCH])).find_id("Charade", 1963, 1) is None


def test_find_id_tolerates_null_external_ids() -> None:
    search = {"data": {"popularTitles": {"edges": [
        {"node": {"id": "tm1", "content": {"title": "Charade", "originalReleaseYear": 1963, "externalIds": None}}},
        {"node": {"id": "tm28600", "content": {"title": "Charade", "originalReleaseYear": 1963,
                                               "externalIds": {"tmdbId": "4808"}}}},
    ]}}}
    assert make(FakeJustWatchApi([search])).find_id("Charade", 1963, 4808) == JustWatchMatch("tm28600")


def test_find_id_falls_back_to_title_and_year_without_tmdb() -> None:
    assert make(FakeJustWatchApi([SEARCH])).find_id("charade", 2002, None) == JustWatchMatch("tm999")
    assert make(FakeJustWatchApi([SEARCH])).find_id("Charade", 1999, None) is None


def test_offers_keep_playable_and_dedupe() -> None:
    api = FakeJustWatchApi([OFFERS])
    assert make(api).title("tm28600").offers == [
        StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/682992"),
        StreamOffer("amazonprimevideo", "Amazon Prime Video", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.30b6"),
        StreamOffer("hoopla", "Hoopla", "https://www.hoopladigital.com/title/11490644"),
    ]
    assert api.requests[0]["variables"]["id"] == "tm28600"


def _offer(monetization: str, tech: str, name: str, quality: str = "HD", price: float | None = None,
           audio: list[str] | None = None, url: str = "") -> dict:
    return {
        "monetizationType": monetization, "presentationType": quality, "audioLanguages": audio or [],
        "retailPrice": None if price is None else f"CA$ {price:.2f}", "retailPriceValue": price,
        "standardWebURL": url or f"https://example.com/{tech}", "package": {"clearName": name, "technicalName": tech},
    }


def test_offer_is_french_when_any_of_its_qualities_lists_french_audio() -> None:
    raw = [
        _offer("FLATRATE", "netflix", "Netflix", "SD", audio=["en"]),
        _offer("FLATRATE", "netflix", "Netflix", "HD", audio=["en", "fr"]),
        _offer("FLATRATE", "crave", "Crave", audio=[]),
    ]
    offers = make(FakeJustWatchApi([{"data": {"node": {"offers": raw}}}])).title("tm1").offers
    assert [(o.service_id, o.french_audio) for o in offers] == [("netflix", True), ("crave", False)]

def test_offer_records_when_it_ends() -> None:
    raw = [
        {**_offer("FLATRATE", "crave", "Crave"), "availableToTime": "2027-01-31T04:59:59Z"},
        _offer("FLATRATE", "netflix", "Netflix"),
    ]
    offers = make(FakeJustWatchApi([{"data": {"node": {"offers": raw}}}])).title("tm1").offers
    assert [(o.service_id, o.available_to) for o in offers] == [("crave", "2027-01-31"), ("netflix", None)]


def test_rentals_merge_qualities_per_store_and_kind_cheapest_first() -> None:
    raw = [
        _offer("RENT", "itunes", "Apple TV Store", "_4K", 6.99, ["en", "fr"]),
        _offer("RENT", "itunes", "Apple TV Store", "SD", 4.99, ["en"]),
        _offer("RENT", "itunes", "Apple TV Store", "HD", 6.99, ["en"]),
        _offer("BUY", "itunes", "Apple TV Store", "HD", 9.99, ["en"]),
        _offer("RENT", "plex", "Plex", "HD", 5.99),
        _offer("CINEMA", "landmarkcinemas", "Landmark Cinemas", "CANVAS"),
        _offer("RENT", "justwatchtvstore", "JustWatch TV Store", "HD", 1.99),
        _offer("FLATRATE", "netflix", "Netflix", audio=["fr"]),
    ]
    title = make(FakeJustWatchApi([{"data": {"node": {"offers": raw}}}])).title("tm1")
    assert title.rentals == [
        RentalOffer("itunes", "Apple TV Store", "rent", "CA$ 4.99", ("SD", "HD", "4K"), True, "https://example.com/itunes"),
        RentalOffer("plex", "Plex", "rent", "CA$ 5.99", ("HD",), False, "https://example.com/plex"),
        RentalOffer("itunes", "Apple TV Store", "buy", "CA$ 9.99", ("HD",), False, "https://example.com/itunes"),
    ]
    assert [o.service_id for o in title.offers] == ["netflix"]


def test_graphql_errors_raise() -> None:
    api = FakeJustWatchApi([{"errors": [{"message": "boom"}]}])
    with pytest.raises(JustWatchError, match="boom"):
        make(api).title("tm1")


def test_http_error_raises() -> None:
    with pytest.raises(JustWatchError, match="503"):
        make(FakeJustWatchApi(status=503)).title("tm1")


def test_unreachable_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(JustWatchError):
        JustWatch(transport=httpx.MockTransport(down)).title("tm1")


def test_unknown_node_gives_no_offers() -> None:
    assert make(FakeJustWatchApi([{"data": {"node": None}}])).title("tm0").offers == []


def test_search_paged_returns_has_more_and_cursor() -> None:
    search = {"data": {"popularTitles": {
        "edges": [{"node": {"id": "tm1", "content": {"title": "Tootsie", "originalReleaseYear": 1982,
                                                     "posterUrl": None, "externalIds": {"tmdbId": "10661"}},
                          "offers": []}}],
        "pageInfo": {"hasNextPage": True, "endCursor": "CURSOR_XYZ"},
    }}}
    hits, has_more, cursor = make(FakeJustWatchApi([search])).search_paged("tootsie")
    assert has_more is True
    assert cursor == "CURSOR_XYZ"
    assert hits == [(SearchHit("Tootsie", 1982, None, 10661, "tm1"), ())]


def test_search_paged_sends_first_and_after() -> None:
    api = FakeJustWatchApi([{"data": {"popularTitles": {"edges": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}])
    make(api).search_paged("x", first=50, after="CURSOR_ABC")
    assert api.requests[0]["variables"] == {"c": "CA", "l": "en", "q": "x", "first": 50, "after": "CURSOR_ABC"}


def test_search_paged_end_of_results() -> None:
    api = FakeJustWatchApi([{"data": {"popularTitles": {"edges": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}])
    hits, has_more, cursor = make(api).search_paged("x")
    assert hits == [] and has_more is False and cursor is None
