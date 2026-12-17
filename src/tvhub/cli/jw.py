"""`tvhub jw`: exercise the JustWatch integration directly."""

import argparse

from ..config import Config
from ..letterboxd import slug_from_ref
from .common import make_justwatch, make_letterboxd


def register(sub: argparse._SubParsersAction) -> None:
    jw = sub.add_parser("jw", help="streaming availability via JustWatch")
    jsub = jw.add_subparsers(dest="jw_cmd", required=True)
    offers = jsub.add_parser("offers", help="playable offers for a Letterboxd film")
    offers.add_argument("ref", help="Letterboxd film URL or slug")
    offers.set_defaults(func=_offers)


def _offers(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    jw = make_justwatch(config)
    match = jw.find_id(info.title, info.year, info.tmdb_id)
    print(f"{info.title} ({info.year}) · tmdb {info.tmdb_id} · justwatch {match.id if match else None}")
    if match is None:
        print("not found on JustWatch")
        return
    offers = jw.offers(match.id)
    if not offers:
        print(f"no playable offers in {config.country}")
    for offer in offers:
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}")
