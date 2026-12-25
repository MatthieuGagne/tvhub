"""Stand-in for tvhub.justwatch.JustWatch in Hub/API tests."""

from tvhub.justwatch import JustWatchDetails, JustWatchMatch, JustWatchTitle
from tvhub.models import RentalOffer, SearchHit, StreamOffer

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
        search_results: list[SearchHit] | None = None,
        has_more: bool = False,
        next_cursor: str | None = None,
    ) -> None:
        self.offer_list = list(offers)
        self.jw_id = jw_id
        self.search_results = list(search_results or [])
        self.has_more = has_more
        self.next_cursor = next_cursor
        self.find_calls: list[tuple[str, int | None, int | None]] = []
        self.title_calls: list[str] = []
        self.search_calls: list[str] = []
        self.film_details = JustWatchDetails()
        self.rentals: list[RentalOffer] = []

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> JustWatchMatch | None:
        self.find_calls.append((title, year, tmdb_id))
        if self.jw_id is None:
            return None
        return JustWatchMatch(id=self.jw_id)

    def title(self, jw_id: str) -> JustWatchTitle:
        self.title_calls.append(jw_id)
        return JustWatchTitle(list(self.offer_list), self.film_details, list(self.rentals))

    def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
        hits, _, _ = self.search_paged(query)
        return hits

    def search_paged(
        self, query: str, first: int = 30, after: str | None = None
    ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
        self.search_calls.append(query)
        return [(hit, ()) for hit in self.search_results], self.has_more, self.next_cursor

