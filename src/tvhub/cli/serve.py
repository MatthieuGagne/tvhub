"""`tvhub serve`: run the web app."""

import argparse
import logging
from pathlib import Path

from .. import wiring
from ..config import Config, normalize_api_token
from ..session import is_loopback_host

UI_DIR = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def register(sub: argparse._SubParsersAction) -> None:
    sub.add_parser("serve", help="run the web app").set_defaults(func=_serve)


def _check_listen_host(host: str, api_token: str | None) -> None:
    """serve refuses to listen beyond the loopback without an API token (fail closed)."""
    if normalize_api_token(api_token) is None and not is_loopback_host(host):
        raise ValueError(
            f"host {host!r} is not loopback, but no API token is configured. "
            'Set TVHUB_API_TOKEN, or set host = "127.0.0.1" to serve the PC\'s own browser only.'
        )


def _serve(config: Config, args: argparse.Namespace) -> None:
    import uvicorn

    from ..api import create_app
    from ..session import load_or_create_secret

    _check_listen_host(config.host, config.api_token)
    hub = wiring.hub(config, sandbox=args.sandbox)
    logging.getLogger(__name__).info("database: %s", hub.database.describe())
    hub.startup()
    secret = load_or_create_secret(config.db_path.with_name("tvhub.session")) if config.local_session else None
    app = create_app(
        hub,
        UI_DIR,
        api_token=config.api_token,
        local_session=config.local_session,
        port=config.port,
        session_secret=secret,
    )
    # tvhub serve is the origin server (no reverse proxy), and the loopback session gate reads the
    # true socket peer; forwarding headers would let a spoofed X-Forwarded-For change it.
    uvicorn.run(app, host=config.host, port=config.port, proxy_headers=False)
