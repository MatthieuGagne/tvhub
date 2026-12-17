"""Stand-in for tvhub.justwatch.JustWatch in Hub/API tests."""

from tvhub.models import StreamOffer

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
    def __init__(self, offers: list[StreamOffer] = OFFERS, jw_id: str | None = "tm1") -> None:
        self.offer_list = list(offers)
        self.jw_id = jw_id
        self.find_calls: list[tuple[str, int | None, int | None]] = []
        self.offer_calls: list[str] = []

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> str | None:
        self.find_calls.append((title, year, tmdb_id))
        return self.jw_id

    def offers(self, jw_id: str) -> list[StreamOffer]:
        self.offer_calls.append(jw_id)
        return list(self.offer_list)
