"""`tvhub recommend`: on-demand recommendations."""

import argparse

from .. import wiring
from ..config import Config


def register(sub: argparse._SubParsersAction) -> None:
    rec = sub.add_parser("recommend", help="on-demand film recommendations")
    rsub = rec.add_subparsers(dest="recommend_cmd", required=True)
    rsub.add_parser("refresh", help="build a new recommendation batch").set_defaults(func=_refresh)
    rsub.add_parser("show", help="print the latest recommendation batch").set_defaults(func=_show)


def _print(body: dict) -> None:
    batch = body.get("batch")
    if batch is None:
        print("No recommendations yet.")
        return
    print(f"Batch {batch['id']} — generated {batch['created_at']} — {len(body['items'])} picks")
    for item in body["items"]:
        print(f"{item['position'] + 1:2d}. {item['title']} ({item['year'] or '?'}) — {item['score']:g} [{item['source']}]")
        if item.get("reason"):
            print(f"    {item['reason']}")
    if body["maybe_later"]:
        print("Maybe later:")
        for item in body["maybe_later"]:
            print(f"  - {item['title']} ({item['year'] or '?'})")


def _refresh(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    hub.startup()
    body = hub.refresh_recommendations()
    _print(body)


def _show(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    body = hub.recommendations()
    if body.get("status") == "failed" and body.get("last_error"):
        print(f"Last refresh failed: {body['last_error']}")
    _print(body)
