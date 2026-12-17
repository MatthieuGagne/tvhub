"""Stand-in for tvhub.justwatch.JustWatch in Hub/API tests."""

from tvhub.justwatch import JustWatchMatch
from tvhub.models import SearchHit, StreamOffer

POSTER_URL = "https://images.justwatch.com/poster/123/s332/night-of-the-living-dead.jpg"

OFFERS = [
    StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222"),
    StreamOffer(
        "amazonprimevideo", "Amazon Prime Video",
        "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
    ),
    StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743"),
    StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701"),
]


class StubJustWatch:
    def __init__(
        self,
        offers: list[StreamOffer] = OFFERS,
        jw_id: str | None = "tm1",
        poster_url: str | None = POSTER_URL,
        search_results: list[SearchHit] | None = None,
    ) -> None:
        self.offer_list = list(offers)
        self.jw_id = jw_id
        self.poster_url = poster_url
        self.search_results = list(search_results or [])
        self.find_calls: list[tuple[str, int | None, int | None]] = []
        self.offer_calls: list[str] = []
        self.search_calls: list[str] = []

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> JustWatchMatch | None:
        self.find_calls.append((title, year, tmdb_id))
        if self.jw_id is None:
            return None
        return JustWatchMatch(id=self.jw_id, poster_url=self.poster_url)

    def offers(self, jw_id: str) -> list[StreamOffer]:
        self.offer_calls.append(jw_id)
        return list(self.offer_list)

    def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        self.search_calls.append(query)
        return [(hit, ()) for hit in self.search_results]

    def popular(self, first: int = 100, offset: int = 0):
        return []
