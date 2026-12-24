"""Playback: launch a film on a Roku channel and verify it started playing."""

import logging
import math
from collections.abc import Callable, Iterator
from typing import Any

from . import library
from .errors import Conflict, NotFound
from .models import Plan, PlanKind
from .resolver import plan_for, rule_for
from .roku import Roku, RokuError

log = logging.getLogger(__name__)

VERIFY_DELAY_S = 8.0
POST_LAUNCH_POLL_INTERVAL_S = 0.5
POST_LAUNCH_CHANNEL_TIMEOUT_S = 15.0
POST_LAUNCH_PLAYER_POLL_S = 1.0
PLAYING_STATES = {"play", "pause", "buffer"}


def wait_for_channel(roku: Roku, channel_id: str, *, sleep: Callable[[float], None]) -> bool:
    """Poll active-app until the launched channel is active, up to POST_LAUNCH_CHANNEL_TIMEOUT_S."""
    polls = round(POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S)
    logged = False
    for attempt in range(polls + 1):
        try:
            active = roku.active_app()
        except RokuError as e:
            if not logged:
                log.warning("active-app query failed while waiting for channel %s: %s", channel_id, e)
                logged = True
            active = None
        if active is not None and active.id == channel_id:
            return True
        if attempt < polls:
            sleep(POST_LAUNCH_POLL_INTERVAL_S)
    return False


def press_post_launch_key(
    roku: Roku, key: str, *, attempts: int, retry_s: float, sleep: Callable[[float], None]
) -> None:
    """Press key until the player leaves state close, polling up to retry_s after each press."""
    try:
        if roku.media_player().state != "close":
            return
    except RokuError as e:
        log.warning("media-player query failed before post-launch key: %s", e)
    polls = max(1, math.ceil(retry_s / POST_LAUNCH_PLAYER_POLL_S)) if retry_s > 0 else 1
    for _ in range(attempts):
        roku.keypress(key)
        for _ in range(polls):
            if retry_s > 0:
                sleep(POST_LAUNCH_PLAYER_POLL_S)
            try:
                media = roku.media_player()
            except RokuError as e:
                log.warning("media-player query failed after post-launch key: %s", e)
                continue
            if media.state != "close":
                return


class Playback:
    """Launch a film and verify it started playing. Depends on Hub's db/roku/now/sleep."""

    def __init__(
        self,
        db: Callable[[], Iterator[Any]],
        roku: Callable[[], Roku],
        now: Callable[[], str],
        sleep: Callable[[float], None],
        remote: bool,
    ) -> None:
        self.db = db
        self.roku = roku
        self.now = now
        self.sleep = sleep
        self.remote = remote

    def play(self, film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]:
        with self.db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            service = library.get_service(conn, service_id)
            if service is None or not service.subscribed or service.channel_id is None:
                raise Conflict(f"service {service_id!r} is not subscribed or has no Roku channel")
            try:
                plan = plan_for(service, library.list_links(conn, film_id), kind)
            except ValueError as e:
                raise Conflict(str(e)) from e
        if not self.remote:
            self.roku().launch(plan.channel_id, self._launch_params(plan))
        with self.db() as conn:
            session_id = library.create_session(
                conn, film_id, service_id, plan.kind, self.now(), channel_id=plan.channel_id
            )
        return session_id, plan

    @staticmethod
    def _launch_params(plan: Plan) -> dict[str, str] | None:
        if plan.kind != "deep_link":
            return None
        return {"contentId": plan.content_id or "", "mediaType": plan.media_type or "movie"}

    def ecp_action(self, plan: Plan) -> dict:
        """What the phone sends to the Roku for `plan` in remote mode."""
        post = None
        if plan.post_launch_key:
            rule = rule_for(plan.service_id)
            post = {
                "key": plan.post_launch_key, "settle_s": rule.post_launch_settle_s,
                "attempts": rule.post_launch_attempts, "retry_s": rule.post_launch_retry_s,
            }
        return {"channel_id": plan.channel_id, "params": self._launch_params(plan), "post_launch": post}

    def post_launch(self, plan: Plan) -> None:
        """Wait for the launched channel and press its post-launch key; safe to run in the background."""
        if not plan.post_launch_key:
            return
        try:
            roku = self.roku()
            if not wait_for_channel(roku, plan.channel_id, sleep=self.sleep):
                log.warning(
                    "channel %s did not become active within %.0f s; skipping key %s",
                    plan.channel_id, POST_LAUNCH_CHANNEL_TIMEOUT_S, plan.post_launch_key,
                )
                return
            rule = rule_for(plan.service_id)
            if rule.post_launch_settle_s:
                self.sleep(rule.post_launch_settle_s)
            press_post_launch_key(
                roku, plan.post_launch_key,
                attempts=rule.post_launch_attempts, retry_s=rule.post_launch_retry_s, sleep=self.sleep,
            )
        except RokuError as e:
            log.warning("post-launch key for channel %s failed: %s", plan.channel_id, e)

    def verify_launch(self, session_id: int, plan: Plan) -> bool:
        self.sleep(VERIFY_DELAY_S)
        media = None
        try:
            roku = self.roku()
            active = roku.active_app()
            media = roku.media_player()
            ok = active is not None and active.id == plan.channel_id and media.state in PLAYING_STATES
        except RokuError as e:
            log.warning("launch verification for session %d failed: %s", session_id, e)
            ok = False
        self.record_launch_check(
            session_id, ok, media.position_s if media else None, media.duration_s if media else None,
            plan.link_source,
        )
        return ok

    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> dict:
        """Store a launch verification, whether this backend or the phone ran it."""
        with self.db() as conn:
            session = library.get_session(conn, session_id)
            if session is None:
                raise NotFound(f"session {session_id}")
            library.set_launch_check(conn, session_id, "ok" if ok else "failed")
            if ok:
                library.update_session_progress(conn, session_id, position_s, duration_s)
        with self.db() as conn:
            row = library.get_session(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        return dict(row)
