"""`tvhub probe`: talk to the TV directly, to establish real-device facts."""

import argparse
import time

from ..config import Config
from ..playback import press_post_launch_key, wait_for_channel
from ..roku import Roku, RokuError, discover
from .common import make_roku

POLL_INTERVAL_S = 2.0
KEY_INTERVAL_S = 0.5


def register(sub: argparse._SubParsersAction) -> None:
    probe = sub.add_parser("probe", help="talk to the TV directly")
    psub = probe.add_subparsers(dest="probe_cmd", required=True)

    psub.add_parser("discover", help="find a Roku on the LAN via SSDP").set_defaults(func=_discover)
    psub.add_parser("info", help="device info and installed apps").set_defaults(func=_info)

    launch = psub.add_parser("launch", help="launch a channel, then watch the player state")
    launch.add_argument("channel")
    launch.add_argument("--content-id")
    launch.add_argument("--media-type", default="movie")
    launch.add_argument("--key", help="key to press once the channel is active, e.g. Select or Play")
    launch.add_argument("--settle", type=float, default=0.0, help="seconds to wait after the channel activates")
    launch.add_argument("--attempts", type=int, default=1, help="how many times to press --key until the player opens")
    launch.add_argument("--retry", type=float, default=0.0, help="seconds between --key presses")
    launch.add_argument("--seconds", type=int, default=20, help="how long to watch the player state")
    launch.set_defaults(func=_launch)

    keys = psub.add_parser("keys", help="press keys in order, e.g. Home Down Select")
    keys.add_argument("keys", nargs="+")
    keys.set_defaults(func=_keys)

    watch = psub.add_parser("watch", help="print active app and player state")
    watch.add_argument("--seconds", type=int, default=20)
    watch.set_defaults(func=_watch)


def _discover(config: Config, args: argparse.Namespace) -> None:
    print(discover() or "no Roku answered within 3 s")


def _info(config: Config, args: argparse.Namespace) -> None:
    roku = make_roku(config)
    info = roku.device_info()
    for key in ("model-name", "friendly-device-name", "software-version", "software-build"):
        print(f"{key}: {info.get(key, '?')}")
    for app in roku.apps():
        print(f"app {app.id}\t{app.name}")


def _poll(roku: Roku, seconds: int) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        time.sleep(POLL_INTERVAL_S)
        try:
            active = roku.active_app()
            media = roku.media_player()
        except RokuError as e:
            print(f"query failed: {e}")
            continue
        app = f"{active.id} {active.name}" if active else "home"
        print(f"active={app} state={media.state} pos={media.position_s}/{media.duration_s}")


def _launch(config: Config, args: argparse.Namespace) -> None:
    roku = make_roku(config)
    params = {"contentId": args.content_id, "mediaType": args.media_type} if args.content_id else None
    roku.launch(args.channel, params)
    print(f"launched {args.channel} {params or ''}")
    if args.key:
        if wait_for_channel(roku, args.channel, sleep=time.sleep):
            if args.settle:
                time.sleep(args.settle)
            press_post_launch_key(
                roku, args.key, attempts=args.attempts, retry_s=args.retry, sleep=time.sleep,
            )
            print(f"pressed {args.key}")
        else:
            print(f"channel {args.channel} did not become active; skipped {args.key}")
    _poll(roku, args.seconds)


def _keys(config: Config, args: argparse.Namespace) -> None:
    roku = make_roku(config)
    for key in args.keys:
        roku.keypress(key)
        print(f"pressed {key}")
        time.sleep(KEY_INTERVAL_S)


def _watch(config: Config, args: argparse.Namespace) -> None:
    _poll(make_roku(config), args.seconds)
