"""`tvhub lb`: exercise the Letterboxd integration directly."""

import argparse
from datetime import date

from ..config import Config
from ..letterboxd import slug_from_ref
from ..models import LogRequest
from .common import make_letterboxd


def register(sub: argparse._SubParsersAction) -> None:
    lb = sub.add_parser("lb", help="Letterboxd via lbd")
    lsub = lb.add_subparsers(dest="lb_cmd", required=True)

    film = lsub.add_parser("film", help="film details")
    film.add_argument("ref", help="Letterboxd film URL or slug")
    film.set_defaults(func=_film)

    offers = lsub.add_parser("offers", help="streaming offers with the services' own URLs")
    offers.add_argument("ref")
    offers.set_defaults(func=_offers)

    log = lsub.add_parser("log", help="log a diary entry (dry-run unless --post)")
    log.add_argument("ref")
    log.add_argument("--date", type=date.fromisoformat, default=date.today())
    log.add_argument("--rating", type=float)
    log.add_argument("--review")
    log.add_argument("--tags", default="")
    log.add_argument("--like", action="store_true")
    log.add_argument("--rewatch", action="store_true")
    log.add_argument("--post", action="store_true", help="really post to Letterboxd")
    log.set_defaults(func=_log)


def _film(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    print(f"{info.title} ({info.year}) · {info.director} · {info.runtime} min")
    print(f"slug: {info.slug}")
    print(f"poster: {info.poster_url}")


def _offers(config: Config, args: argparse.Namespace) -> None:
    offers = make_letterboxd(config).stream_offers(slug_from_ref(args.ref))
    if not offers:
        print("no streaming offers")
    for offer in offers:
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}")


def _log(config: Config, args: argparse.Namespace) -> None:
    req = LogRequest(
        watched_date=args.date,
        rating=args.rating,
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=tuple(t.strip() for t in args.tags.split(",") if t.strip()),
    )
    out = make_letterboxd(config).log(slug_from_ref(args.ref), req, dry_run=not args.post)
    print(out.strip() or ("posted" if args.post else "dry run: no output"))
