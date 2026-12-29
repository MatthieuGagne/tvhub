"""`tvhub openapi`: write the API schema the frontend's types are generated from."""

import argparse
import json
from pathlib import Path

from .. import wiring
from ..config import Config

DEFAULT_OUT = Path(__file__).resolve().parents[3] / "frontend" / "openapi.json"


def register(sub: argparse._SubParsersAction) -> None:
    cmd = sub.add_parser("openapi", help="write the HTTP API schema (frontend/openapi.json)")
    cmd.add_argument("--out", type=Path, default=DEFAULT_OUT)
    cmd.set_defaults(func=_openapi)


def _openapi(config: Config, args: argparse.Namespace) -> None:
    from ..api import create_app

    # Building the app opens no database connection; the hub is only read by route handlers.
    schema = create_app(wiring.hub(config, sandbox=True)).openapi()
    with args.out.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(schema, indent=2) + "\n")
