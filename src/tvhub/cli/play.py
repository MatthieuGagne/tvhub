"""`tvhub play`: Letterboxd film → deep link on the TV."""

import argparse
import time

from ..config import Config
from ..letterboxd import slug_from_ref
from ..resolver import links_from_offers, rule_for
from .common import make_justwatch, make_letterboxd, make_roku

POST_LAUNCH_WAIT_S = 2.0


def register(sub: argparse._SubParsersAction) -> None:
    play = sub.add_parser("play", help="start a Letterboxd film on the TV")
    play.add_argument("ref", help="Letterboxd film URL or slug")
    play.add_argument("--dry-run", action="store_true", help="resolve only, do not touch the TV")
    play.set_defaults(func=_play)


def _play(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    jw = make_justwatch(config)
    jw_id = jw.find_id(info.title, info.year, info.tmdb_id)
    offers = jw.offers(jw_id) if jw_id else []
    links = links_from_offers(offers)
    print(f"{info.title} ({info.year})")
    service_id = next((s for s in config.services if s in links), None)
    if service_id is None:
        names = sorted({o.service_name for o in offers})
        print("not streaming on your services; streaming on: " + (", ".join(names) or "nothing"))
        return
    content_id, media_type = links[service_id]
    rule = rule_for(service_id)
    print(f"{rule.name}: channel {rule.channel_id}, contentId={content_id}, key={rule.post_launch_key}")
    if args.dry_run or rule.channel_id is None:
        return
    roku = make_roku(config)
    roku.launch(rule.channel_id, {"contentId": content_id, "mediaType": media_type})
    if rule.post_launch_key:
        time.sleep(POST_LAUNCH_WAIT_S)
        roku.keypress(rule.post_launch_key)
    print("launched")
