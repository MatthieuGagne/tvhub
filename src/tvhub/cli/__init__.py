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


SANDBOX_HELP = "use the Sandbox (<db_path stem>.sandbox.db next to db_path), never the Live database"


def _add_sandbox(parser: argparse.ArgumentParser, seen: set[int]) -> None:
    """--sandbox on every subcommand as well; there an omitted flag keeps the value parsed above it."""
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        for child in action.choices.values():
            if id(child) in seen:  # an alias maps to the same parser
                continue
            seen.add(id(child))
            child.add_argument("--sandbox", action="store_true", default=argparse.SUPPRESS, help=SANDBOX_HELP)
            _add_sandbox(child, seen)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tvhub")
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("TVHUB_CONFIG", "config.toml")))
    parser.add_argument("--sandbox", action="store_true", help=SANDBOX_HELP)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in COMMANDS:
        command.register(sub)
    _add_sandbox(parser, set())
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        args.func(load_config(args.config), args)
    except EXPECTED_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
