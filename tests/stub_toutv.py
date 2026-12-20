"""Stand-in for tvhub.toutv.TouTv in Hub/API tests."""

from tvhub.models import TouTvTitle
from tvhub.toutv import TouTvError

FILMS = [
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
        image_url="https://images.tou.tv/tootsie.jpg?im=Resize=(320)",
    ),
]

SERIES = [
    TouTvTitle(
        kind="serie",
        slug="antigang",
        key="2424975838",
        title="Antigang",
        info="Crime et police | 2 saisons",
        tier="Member",
    ),
]

TITLES = FILMS + SERIES


class StubTouTv:
    def __init__(self, titles: list[TouTvTitle] | None = None, fail: bool = False) -> None:
        self.titles = list(TITLES if titles is None else titles)
        self.fail = fail
        self.calls = 0

    def fetch_titles(self) -> list[TouTvTitle]:
        self.calls += 1
        if self.fail:
            raise TouTvError("TOU.TV unreachable: no route")
        return list(self.titles)
