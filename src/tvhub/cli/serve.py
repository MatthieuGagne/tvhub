"""`tvhub serve`: run the web app."""

import argparse
from pathlib import Path

from ..config import Config
from .common import make_hub

UI_DIR = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def register(sub: argparse._SubParsersAction) -> None:
    sub.add_parser("serve", help="run the web app").set_defaults(func=_serve)


def _serve(config: Config, args: argparse.Namespace) -> None:
    import uvicorn

    from ..api import create_app

    hub = make_hub(config)
    hub.startup()
    uvicorn.run(create_app(hub, UI_DIR, api_token=config.api_token), host=config.host, port=config.port)
