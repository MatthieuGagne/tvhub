"""`tvhub play|prompt|log|close`: the play-to-log flow through the Hub."""

import argparse

from .. import wiring
from ..config import Config
from ..playback import FilmTarget
from .common import add_film_refs, add_log_options, log_request, resolve_cli_ref


def register(sub: argparse._SubParsersAction) -> None:
    play = sub.add_parser("play", help="start a film on the TV")
    add_film_refs(play)
    play.add_argument("--service", help="use this service's plan (default: first plan)")
    play.add_argument("--open", action="store_true", help="only open the channel, no deep link")
    play.set_defaults(func=_play)

    sub.add_parser("prompt", help="show the most recent unanswered play session").set_defaults(func=_prompt)

    log = sub.add_parser("log", help="log a play session to the diary")
    log.add_argument("session_id", type=int)
    add_log_options(log)
    log.set_defaults(func=_log)

    close = sub.add_parser("close", help="answer a play session without logging")
    close.add_argument("session_id", type=int)
    close.add_argument("status", choices=["unfinished", "not_watched"])
    close.set_defaults(func=_close)


def _play(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    hub.startup()
    detail = hub.film(resolve_cli_ref(hub, args.ref))
    film = detail.film
    print(f"{film.title} ({film.year})")
    plans = [p for p in detail.plans if args.service in (None, p.service_id)]
    if not plans:
        names = [w.service_name for w in detail.where_to_watch]
        print("not streaming on your services; streaming on: " + (", ".join(names) or "nothing"))
        return
    plan = plans[0]
    kind = "open" if args.open else plan.kind
    launch = hub.start(FilmTarget(film.id, plan.service_id, kind))
    used = launch.plan
    print(
        f"session {launch.session_id}: {used.kind} on {used.service_name} "
        f"(contentId={used.content_id})"
    )
    if launch.action is not None:
        print("remote mode: the phone controls the TV; open the app to play this session")
        return
    assert launch.finish is not None
    print("verifying…")
    ok = launch.finish()
    print("playing ✓" if ok else "did not start (launch_check=failed)")


def _prompt(config: Config, args: argparse.Namespace) -> None:
    session = wiring.hub(config, sandbox=args.sandbox).current_sessions().open
    if session is None:
        print("no open session")
        return
    print(f"session {session.id}: {session.title} started {session.started_at} "
          f"(launch_check={session.launch_check}, position={session.last_position_s}/{session.duration_s})")


def _log(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    hub.startup()
    film_id = hub.session(args.session_id).film_id
    result = hub.log_film(film_id, log_request(args), session_id=args.session_id)
    print(f"diary entry {result.diary_entry_id}: {result.lb_sync_state}")


def _close(config: Config, args: argparse.Namespace) -> None:
    session = wiring.hub(config, sandbox=args.sandbox).close(args.session_id, args.status)
    print(f"session {session.id}: {session.status}")
