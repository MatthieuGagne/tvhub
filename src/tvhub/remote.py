"""Remote: Roku remote control and now-playing, gated to direct mode."""

import logging
from collections.abc import Callable, Iterator
from typing import Any

from . import library
from .errors import RemoteModeDisabled
from .roku import Roku, is_remote_key

log = logging.getLogger(__name__)


class Remote:
    """Roku remote-control surface. Depends on Hub's db/roku and the remote-mode flag."""

    def __init__(
        self,
        db: Callable[[], Iterator[Any]],
        roku: Callable[[], Roku],
        remote: bool,
    ) -> None:
        self.db = db
        self.roku = roku
        self.remote = remote

    def _require_direct(self) -> None:
        if self.remote:
            raise RemoteModeDisabled("the app controls the TV directly in remote mode")

    def press(self, key: str) -> None:
        self._require_direct()
        if not is_remote_key(key):
            raise ValueError(f"not a remote key: {key}")
        self.roku().keypress(key)

    def remote_apps(self) -> list[dict]:
        """Installed apps, subscribed services first in configured order, then the TV's order."""
        self._require_direct()
        rank = {channel: i for i, channel in enumerate(self.remote_context()["subscribed_channels"])}
        apps = sorted(self.roku().apps(), key=lambda a: rank.get(a.id, len(rank)))
        return [{"id": a.id, "name": a.name, "subscribed": a.id in rank} for a in apps]

    def app_icon(self, app_id: str) -> tuple[bytes, str]:
        self._require_direct()
        return self.roku().icon(app_id)

    def launch_app(self, app_id: str) -> None:
        self._require_direct()
        self.roku().launch(app_id)

    def remote_context(self) -> dict:
        """Database facts the remote and Now Playing need: subscribed channels in configured order."""
        with self.db() as conn:
            subscribed = [s.channel_id for s in library.list_services(conn, subscribed_only=True) if s.channel_id]
        return {"subscribed_channels": subscribed}

    def now_playing(self) -> dict:
        """TV state only; the client matches it against the open session."""
        self._require_direct()
        roku = self.roku()
        app = roku.active_app()
        media = roku.media_player()
        return {
            "app": None if app is None else {"id": app.id, "name": app.name},
            "state": media.state,
            "position_s": media.position_s,
            "duration_s": media.duration_s,
        }
