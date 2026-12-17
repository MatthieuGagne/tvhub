"""Stand-in for tvhub.toutv.TouTv in Hub/API tests."""

from tvhub.models import TouTvFilm
from tvhub.toutv import TouTvError

FILMS = [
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
]


class StubTouTv:
    def __init__(self, films: list[TouTvFilm] | None = None, fail: bool = False) -> None:
        self.films = list(FILMS if films is None else films)
        self.fail = fail
        self.calls = 0

    def fetch_films(self) -> list[TouTvFilm]:
        self.calls += 1
        if self.fail:
            raise TouTvError("TOU.TV unreachable: no route")
        return list(self.films)
