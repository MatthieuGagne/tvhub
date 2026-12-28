"""tvhub command line. Each command group is a module with register(sub)."""

import argparse
import logging
import os
import sys
from pathlib import Path

from ..config import load_config
from . import diary, films, jw, letterboxd, play, playlist, probe, reco, recommend, seen, serve
from .common import EXPECTED_ERRORS

COMMANDS = (probe, letterboxd, jw, play, recommend, reco, serve, films, diary, playlist, seen)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tvhub")
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("TVHUB_CONFIG", "config.toml")))
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in COMMANDS:
        command.register(sub)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        args.func(load_config(args.config), args)
    except EXPECTED_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
