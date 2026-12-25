"""`tvhub seen|unseen`: mark films seen or not, outside the diary."""

import argparse

from ..config import Config
from .common import add_db_option, add_yes, make_target_hub, require_yes, resolve_cli_ref


def register(sub: argparse._SubParsersAction) -> None:
    seen = sub.add_parser("seen", help="mark films as seen")
    seen.add_argument("refs", nargs="+", metavar="ref", help="film id, tmdb:<id> or title")
    add_db_option(seen)
    seen.set_defaults(func=_seen)

    unseen = sub.add_parser("unseen", help="remove the seen mark from films")
    unseen.add_argument("refs", nargs="+", metavar="ref", help="film id, tmdb:<id> or title")
    add_db_option(unseen)
    add_yes(unseen)
    unseen.set_defaults(func=_unseen)


def _seen(config: Config, args: argparse.Namespace) -> None:
    hub = make_target_hub(config, args)
    for ref in args.refs:
        film_id = resolve_cli_ref(hub, ref)
        hub.mark_seen(film_id)
        print(f"film {film_id}: seen")


def _unseen(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "unseen")
    hub = make_target_hub(config, args)
    for ref in args.refs:
        film_id = resolve_cli_ref(hub, ref)
        print(f"film {film_id}: {'unseen' if hub.unmark_seen(film_id) else 'was not marked seen'}")
