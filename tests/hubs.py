"""Build a Hub for tests at its constructor seam: a temp database file and stub providers by default.

Defaults match what Hub built for itself before #205, so tests that never passed a provider behave as before.
"""

from collections.abc import Callable, Sequence
from pathlib import Path

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from tvhub.config import RecommendConfig, RokuMode
from tvhub.core import Hub, HubSettings, Providers, utcnow
from tvhub.db import Database
from tvhub.deepseek import DeepSeekClient
from tvhub.letterboxd import Letterboxd
from tvhub.pluto import Pluto
from tvhub.roku import Roku
from tvhub.tmdb import Tmdb
from tvhub.toutv import TouTv
from tvhub.youtube import YouTube


def no_lbd(args: list[str]) -> str:
    raise AssertionError(f"lbd called: {args}")


def build_hub(
    path: Path,
    services: Sequence[str] = ("tubi",),
    *,
    letterboxd: Letterboxd | None = None,
    justwatch: object | None = None,
    roku: Callable[[], Roku] | None = None,
    toutv: object | None = None,
    pluto: object | None = None,
    tmdb: object | None = None,
    youtube: object | None = None,
    deepseek: object | None = None,
    recommend: RecommendConfig | None = None,
    letterboxd_sync: bool = False,
    roku_mode: RokuMode = "direct",
    now: Callable[[], str] = utcnow,
    sleep: Callable[[float], None] = lambda s: None,
) -> Hub:
    recommend = recommend if recommend is not None else RecommendConfig()
    if roku is None:
        transport = FakeRoku().transport
        roku = lambda: Roku("x", transport=transport)  # noqa: E731
    providers = Providers(
        letterboxd=letterboxd if letterboxd is not None else Letterboxd(no_lbd),
        justwatch=justwatch if justwatch is not None else StubJustWatch(),
        roku=roku,
        toutv=toutv if toutv is not None else TouTv(),
        pluto=pluto if pluto is not None else Pluto(),
        tmdb=tmdb if tmdb is not None else Tmdb(None),
        youtube=youtube if youtube is not None else YouTube(None),
        deepseek=deepseek if deepseek is not None else DeepSeekClient(model=recommend.model),
    )
    settings = HubSettings(services, recommend, letterboxd_sync, roku_mode)
    return Hub(Database(path), providers, settings, now=now, sleep=sleep)
