"""`tvhub jw`: exercise the JustWatch integration directly."""

import argparse

from .. import wiring
from ..config import Config
from .common import resolve_cli_ref


def register(sub: argparse._SubParsersAction) -> None:
    jw = sub.add_parser("jw", help="streaming availability via JustWatch")
    jsub = jw.add_subparsers(dest="jw_cmd", required=True)
    offers = jsub.add_parser("offers", help="playable offers for a film")
    offers.add_argument("ref", help="film id, tmdb:<id> or title")
    offers.set_defaults(func=_offers)


def _offers(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    detail = hub.film(resolve_cli_ref(hub, args.ref))
    film = detail["film"]
    print(f"{film['title']} ({film['year']}) · tmdb {film['tmdb_id']} · justwatch {film['justwatch_id']}")
    if film["justwatch_id"] is None:
        print("not found on JustWatch")
        return
    title = wiring.justwatch(config).title(film["justwatch_id"])
    if not title.offers:
        print(f"no playable offers in {config.country}")
    for offer in title.offers:
        vf = "\tVF" if offer.french_audio else ""
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}{vf}")
    for rental in title.rentals:
        vf = "\tVF" if rental.vf else ""
        print(f"{rental.service_id}\t{rental.service_name}\t{rental.kind}\t{rental.price}\t{'/'.join(rental.qualities)}{vf}")
