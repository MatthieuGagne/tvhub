"""Factories and error policy shared by CLI commands."""

from ..config import Config
from ..justwatch import JustWatch, JustWatchError
from ..letterboxd import Letterboxd, LbdError, subprocess_runner
from ..roku import Roku, RokuError, RokuUnreachable

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (RokuError, LbdError, JustWatchError, ValueError)


def make_roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)


def make_letterboxd(config: Config) -> Letterboxd:
    return Letterboxd(subprocess_runner(config.lbd))


def make_justwatch(config: Config) -> JustWatch:
    return JustWatch(country=config.country)
