"""`tvhub play|prompt|log|close`: the play-to-log flow through the Hub."""

import argparse
from datetime import date

from ..config import Config
from ..models import LogRequest
from .common import make_hub, resolve_cli_ref


def register(sub: argparse._SubParsersAction) -> None:
    play = sub.add_parser("play", help="start a film on the TV")
    play.add_argument("ref", help="film id, tmdb:<id> or title")
    play.add_argument("--service", help="use this service's plan (default: first plan)")
    play.add_argument("--open", action="store_true", help="only open the channel, no deep link")
    play.set_defaults(func=_play)

    sub.add_parser("prompt", help="show the most recent unanswered play session").set_defaults(func=_prompt)

    log = sub.add_parser("log", help="log a play session to Letterboxd (posts for real)")
    log.add_argument("session_id", type=int)
    log.add_argument("--date", type=date.fromisoformat, default=date.today())
    log.add_argument("--rating", type=float)
    log.add_argument("--review")
    log.add_argument("--tags", default="")
    log.add_argument("--like", action="store_true")
    log.add_argument("--rewatch", action="store_true")
    log.set_defaults(func=_log)

    close = sub.add_parser("close", help="answer a play session without logging")
    close.add_argument("session_id", type=int)
    close.add_argument("status", choices=["unfinished", "not_watched"])
    close.set_defaults(func=_close)


def _play(config: Config, args: argparse.Namespace) -> None:
    hub = make_hub(config)
    hub.startup()
    detail = hub.film(resolve_cli_ref(hub, args.ref))

    film = detail["film"]
    print(f"{film['title']} ({film['year']})")
    plans = [p for p in detail["plans"] if args.service in (None, p["service_id"])]
    if not plans:
        names = [w["service_name"] for w in detail["where_to_watch"]]
        print("not streaming on your services; streaming on: " + (", ".join(names) or "nothing"))
        return
    plan = plans[0]
    kind = "open" if args.open else plan["kind"]
    session_id, used = hub.play(film["id"], plan["service_id"], kind)
    print(f"session {session_id}: {used.kind} on {used.service_name} (contentId={used.content_id}); verifying…")
    hub.post_launch(used)
    ok = hub.verify_launch(session_id, used)
    print("playing ✓" if ok else "did not start (launch_check=failed)")


def _prompt(config: Config, args: argparse.Namespace) -> None:
    session = make_hub(config).prompt()
    if session is None:
        print("no open session")
        return
    print(f"session {session['id']}: {session['title']} started {session['started_at']} "
          f"(launch_check={session['launch_check']}, position={session['last_position_s']}/{session['duration_s']})")


def _log(config: Config, args: argparse.Namespace) -> None:
    hub = make_hub(config)
    hub.startup()
    req = LogRequest(
        watched_date=args.date,
        rating=args.rating,
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=tuple(t.strip() for t in args.tags.split(",") if t.strip()),
    )
    result = hub.log(args.session_id, req)
    print(f"diary entry {result['diary_entry_id']}: {result['lb_sync_state']}"
          + (f" ({result['error']})" if result["error"] else ""))


def _close(config: Config, args: argparse.Namespace) -> None:
    session = make_hub(config).close(args.session_id, args.status)
    print(f"session {session['id']}: {session['status']}")
