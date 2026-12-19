"""`tvhub jw`: exercise the JustWatch integration directly."""

import argparse

from ..config import Config
from .common import make_hub, make_justwatch, resolve_cli_ref


def register(sub: argparse._SubParsersAction) -> None:
    jw = sub.add_parser("jw", help="streaming availability via JustWatch")
    jsub = jw.add_subparsers(dest="jw_cmd", required=True)
    offers = jsub.add_parser("offers", help="playable offers for a film")
    offers.add_argument("ref", help="film id, tmdb:<id> or title")
    offers.set_defaults(func=_offers)


def _offers(config: Config, args: argparse.Namespace) -> None:
    hub = make_hub(config)
    detail = hub.film(resolve_cli_ref(hub, args.ref))
    film = detail["film"]
    print(f"{film['title']} ({film['year']}) · tmdb {film['tmdb_id']} · justwatch {film['justwatch_id']}")
    if film["justwatch_id"] is None:
        print("not found on JustWatch")
        return
    offers = make_justwatch(config).title(film["justwatch_id"]).offers
    if not offers:
        print(f"no playable offers in {config.country}")
    for offer in offers:
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}")
