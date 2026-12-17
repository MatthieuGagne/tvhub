"""Factories and error policy shared by CLI commands."""

from ..config import Config
from ..roku import Roku, RokuError, RokuUnreachable

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (RokuError,)


def make_roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)
