# One Playback Entry Point Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Unify film, TOU.TV and YouTube playback behind `Hub.start(target)`, with the phone and the in-process Roku as the only two adapters and every timing sent to the phone in the action.

**Architecture:** `Playback.start(target)` resolves a `Plan`, launches locally or builds an ECP action for the phone, creates a session when the target is a film or TOU.TV film, and returns a `Launch` carrying `finish` (local mode) or `action` (remote mode). API routes and the CLI call only `Hub.start`; the phone runs one `runLaunch` helper whose timings come from the action.

**Tech Stack:** Python 3.13, FastAPI, pytest, TypeScript, Svelte, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-28-single-playback-entry-design.md`

## Global Constraints

- TOU.TV **films** create a session and get a launch check; TOU.TV series and YouTube go through the same entry point but create no session.
- Remote mode sends nothing to the TV. Local mode performs the launch inside `start` and post-launch/verification inside `finish`.
- `EcpAction` carries `verify_delay_s` (null when there is no session), `channel_timeout_s`, `channel_poll_s`, `player_poll_s`; `post_launch` keeps `key`, `settle_s`, `attempts`, `retry_s`.
- Public `Hub` playback surface is `start` and `record_launch_check`. `Hub.play`, `Hub.ecp_action`, `Hub.post_launch`, `Hub.verify_launch`, `Hub.launch_toutv`, `Hub.launch_youtube` are deleted.
- The phone keeps one-release fallbacks equal to today's timings only for absent action fields.
- Do not touch reco v3 files or the per-service post-launch rules in `resolver.py`.

---

### Task 1: Add `Playback.start` for all three targets

**Files:**
- Modify: `src/tvhub/playback.py`
- Modify: `src/tvhub/core.py` (add `Hub.start`; existing methods stay until Task 2)
- Test: `tests/test_playback_start.py` (create)

**Interfaces:**
- Consumes: `library.get_film`, `library.get_service`, `library.list_links`, `library.get_toutv_title`, `library.find_or_create_film`, `library.create_session`, `resolver.plan_for`, `resolver.rule_for`, `models.Plan`, `models.PlanKind`, `models.TouTvKind`.
- Produces:
  - `FilmTarget(film_id: int, service_id: str, kind: PlanKind)`
  - `TouTvTarget(kind: TouTvKind, slug: str)`
  - `YouTubeTarget(video_id: str)`
  - `LaunchTarget = FilmTarget | TouTvTarget | YouTubeTarget`
  - `Launch(plan: Plan, session_id: int | None, action: dict[str, Any] | None, finish: Callable[[], bool | None] | None = None)`
  - `Playback.start(target: LaunchTarget) -> Launch`
  - `Playback.ecp_action(plan: Plan, *, verify: bool = True) -> dict`
  - `Hub.start(target: LaunchTarget) -> Launch`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_playback_start.py`:

```python
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_toutv import StubTouTv
from stub_youtube import StubYouTube
from tvhub import library
from tvhub.errors import Conflict, NotFound
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    FilmTarget,
    TouTvTarget,
    YouTubeTarget,
)
from tvhub.roku import Roku


def make_hub(tmp_path: Path, fake: FakeRoku, mode: str = "direct", services=("tubi", "prime")):
    hub = build_hub(
        tmp_path / "t.db", list(services), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=StubTouTv(),
        youtube=StubYouTube(), sleep=lambda s: None, roku_mode=mode,
    )
    hub.startup()
    return hub


def seed_film(hub) -> int:
    with hub.database.connect() as conn:
        fid = library.find_or_create_film(
            conn, title="Night of the Living Dead", year=1968, tmdb_id=10331,
            letterboxd_slug="night-of-the-living-dead",
        )
    hub.film_detail("tmdb:10331")  # populate the JustWatch deep link
    return fid


def test_start_film_local_launches_creates_session_and_finish_verifies(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake)
    fake.state = "play"
    fid = seed_film(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]
    assert launch.session_id is not None
    assert launch.action is None
    assert launch.finish is not None
    assert hub.session(launch.session_id)["launch_check"] == "pending"
    assert launch.finish() is True
    assert hub.session(launch.session_id)["launch_check"] == "ok"


def test_start_film_remote_returns_action_with_timings(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote")
    fid = seed_film(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    assert fake.calls == []
    assert launch.finish is None
    assert launch.action == {
        "channel_id": "41468",
        "params": {"contentId": "675222", "mediaType": "movie"},
        "post_launch": None,
        "verify_delay_s": VERIFY_DELAY_S,
        "channel_timeout_s": POST_LAUNCH_CHANNEL_TIMEOUT_S,
        "channel_poll_s": POST_LAUNCH_POLL_INTERVAL_S,
        "player_poll_s": POST_LAUNCH_PLAYER_POLL_S,
    }
    assert launch.session_id is not None
    assert hub.session(launch.session_id)["launch_check"] == "pending"


def test_start_toutv_film_remote_creates_session_and_action(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote", services=("toutv",))
    title = hub.toutv_titles("film")["items"][0]
    launch = hub.start(TouTvTarget("film", title["slug"]))
    assert launch.session_id is not None
    assert launch.action["params"] == {"contentId": title["slug"], "mediaType": "movie"}
    assert launch.action["post_launch"] is None
    assert launch.action["verify_delay_s"] == VERIFY_DELAY_S
    assert fake.calls == []
    assert hub.session(launch.session_id)["service_id"] == "toutv"


def test_start_toutv_series_has_no_session(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote", services=("toutv",))
    title = hub.toutv_titles("serie")["items"][0]
    launch = hub.start(TouTvTarget("serie", title["slug"]))
    assert launch.session_id is None
    assert launch.action["verify_delay_s"] is None
    assert launch.action["params"] == {"contentId": title["slug"], "mediaType": "series"}


def test_start_youtube_local_runs_post_launch_and_has_no_session(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, services=("tubi",))
    fake.state = "play"
    launch = hub.start(YouTubeTarget("dQw4w9WgXcQ"))
    assert launch.session_id is None
    assert launch.plan.content_id == "dQw4w9WgXcQ"
    assert launch.finish is not None
    assert launch.finish() is None
    assert ("POST", "/launch/837?contentId=dQw4w9WgXcQ&mediaType=movie") in fake.calls


def test_start_rejects_unknown_targets(tmp_path: Path) -> None:
    hub = make_hub(tmp_path, FakeRoku())
    with pytest.raises(NotFound):
        hub.start(FilmTarget(999, "tubi", "open"))
    with pytest.raises(Conflict):
        hub.start(FilmTarget(seed_film(hub), "netflix", "open"))
    with pytest.raises(NotFound):
        hub.start(TouTvTarget("film", "nope"))
    with pytest.raises(ValueError):
        hub.start(YouTubeTarget("  "))
```

- [ ] **Step 2: Run the new tests to verify they fail**

Run: `pytest tests/test_playback_start.py -v`
Expected: FAIL with `ImportError: cannot import name 'FilmTarget'` (and `Hub` has no `start`).

- [ ] **Step 3: Implement targets, `Launch`, and `Playback.start`**

In `src/tvhub/playback.py`, update imports and add the dataclasses after the constants:

```python
import logging
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from . import library
from .errors import Conflict, NotFound
from .models import Plan, PlanKind, TouTvKind
from .resolver import plan_for, rule_for
from .roku import Roku, RokuError

log = logging.getLogger(__name__)

VERIFY_DELAY_S = 8.0
POST_LAUNCH_POLL_INTERVAL_S = 0.5
POST_LAUNCH_CHANNEL_TIMEOUT_S = 15.0
POST_LAUNCH_PLAYER_POLL_S = 1.0
PLAYING_STATES = {"play", "pause", "buffer"}


@dataclass(frozen=True)
class FilmTarget:
    film_id: int
    service_id: str
    kind: PlanKind


@dataclass(frozen=True)
class TouTvTarget:
    kind: TouTvKind
    slug: str


@dataclass(frozen=True)
class YouTubeTarget:
    video_id: str


LaunchTarget = FilmTarget | TouTvTarget | YouTubeTarget


@dataclass
class Launch:
    plan: Plan
    session_id: int | None
    action: dict[str, Any] | None
    finish: Callable[[], bool | None] | None = None
```

Replace `Playback.play` with `_resolve` + `start`, and update `ecp_action`:

```python
    def _resolve(self, target: LaunchTarget) -> tuple[Plan, int | None]:
        """The plan and the film id of the session to create (None when there is no session)."""
        if isinstance(target, FilmTarget):
            with self.db() as conn:
                if library.get_film(conn, target.film_id) is None:
                    raise NotFound(f"film {target.film_id}")
                service = library.get_service(conn, target.service_id)
                if service is None or not service.subscribed or service.channel_id is None:
                    raise Conflict(
                        f"service {target.service_id!r} is not subscribed or has no Roku channel"
                    )
                try:
                    plan = plan_for(service, library.list_links(conn, target.film_id), target.kind)
                except ValueError as e:
                    raise Conflict(str(e)) from e
            return plan, target.film_id

        if isinstance(target, TouTvTarget):
            with self.db() as conn:
                title = library.get_toutv_title(conn, target.kind, target.slug)
                if title is None:
                    raise NotFound(f"TOU.TV title {target.slug!r}")
                rule = rule_for("toutv")
                if rule.channel_id is None:
                    raise Conflict("TOU.TV has no Roku channel id")
                plan = Plan(
                    service_id="toutv",
                    service_name=rule.name,
                    kind="deep_link",
                    channel_id=rule.channel_id,
                    content_id=title["slug"],
                    media_type="movie" if target.kind == "film" else "series",
                    post_launch_key=rule.post_launch_key,
                    link_source=None,
                )
                film_id = None
                if target.kind == "film":
                    film_id = library.find_or_create_film(
                        conn, title=title["title"], year=title["year"],
                        tmdb_id=title["tmdb_id"], poster_url=title["poster_url"],
                    )
            return plan, film_id

        video_id = target.video_id.strip()
        if not video_id:
            raise ValueError("video_id is empty")
        rule = rule_for("youtube")
        if rule.channel_id is None:
            raise Conflict("YouTube has no Roku channel id")
        plan = Plan(
            service_id="youtube",
            service_name="YouTube",
            kind="deep_link",
            channel_id=rule.channel_id,
            content_id=video_id,
            media_type="movie",
            post_launch_key=rule.post_launch_key,
            link_source=None,
        )
        return plan, None

    def start(self, target: LaunchTarget) -> Launch:
        plan, film_id = self._resolve(target)
        if not self.remote:
            self.roku().launch(plan.channel_id, launch_params(plan))
        session_id = None
        if film_id is not None:
            with self.db() as conn:
                session_id = library.create_session(
                    conn, film_id, plan.service_id, plan.kind, self.now(), channel_id=plan.channel_id
                )
        if self.remote:
            return Launch(
                plan=plan,
                session_id=session_id,
                action=self.ecp_action(plan, verify=session_id is not None),
            )

        def finish() -> bool | None:
            self.post_launch(plan)
            if session_id is None:
                return None
            return self.verify_launch(session_id, plan)

        return Launch(plan=plan, session_id=session_id, action=None, finish=finish)

    def play(self, film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]:
        launch = self.start(FilmTarget(film_id, service_id, kind))
        assert launch.session_id is not None
        return launch.session_id, launch.plan

    def ecp_action(self, plan: Plan, *, verify: bool = True) -> dict:
        """What the phone sends to the Roku for `plan`, with every timing the phone needs."""
        post = None
        if plan.post_launch_key:
            rule = rule_for(plan.service_id)
            post = {
                "key": plan.post_launch_key, "settle_s": rule.post_launch_settle_s,
                "attempts": rule.post_launch_attempts, "retry_s": rule.post_launch_retry_s,
            }
        return {
            "channel_id": plan.channel_id,
            "params": launch_params(plan),
            "post_launch": post,
            "verify_delay_s": VERIFY_DELAY_S if verify else None,
            "channel_timeout_s": POST_LAUNCH_CHANNEL_TIMEOUT_S,
            "channel_poll_s": POST_LAUNCH_POLL_INTERVAL_S,
            "player_poll_s": POST_LAUNCH_PLAYER_POLL_S,
        }
```

In `src/tvhub/core.py`, extend the existing playback import and add `Hub.start` beside the temporarily retained wrappers:

```python
from .playback import Launch, LaunchTarget, Playback, launch_params
```

```python
    # --- playback ------------------------------------------------------------

    def start(self, target: LaunchTarget) -> Launch:
        return self._playback.start(target)
```

- [ ] **Step 4: Run the new tests to verify they pass**

Run: `pytest tests/test_playback_start.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/playback.py src/tvhub/core.py tests/test_playback_start.py
git commit -m "feat: add Hub.start as the unified playback entry point"
```

---

### Task 2: Cut API and CLI over to `Hub.start`, delete old entry points

**Files:**
- Modify: `src/tvhub/playback.py` (delete `Playback.play`)
- Modify: `src/tvhub/core.py` (delete `play`, `ecp_action`, `post_launch`, `verify_launch`, `launch_toutv`, `launch_youtube`; remove now-unused imports)
- Modify: `src/tvhub/api.py`
- Modify: `src/tvhub/cli/play.py`
- Modify: `tests/test_core.py`
- Modify: `tests/test_remote_mode.py`
- Modify: `tests/test_api.py`
- Modify: `tests/test_youtube_hub.py`
- Modify: `tests/test_cli.py`

**Interfaces:**
- Consumes: `Hub.start`, `Launch`, `FilmTarget`, `TouTvTarget`, `YouTubeTarget` from Task 1.
- Produces:
  - API response JSON on all three launch routes: `{"plan": Plan, "session_id": int | null, "action": dict | null}`.
  - `tvhub play` in remote mode prints a message and never touches the TV or records a launch check.
  - CLI tests for `tvhub play` in direct and remote modes.

- [ ] **Step 1: Write the failing CLI tests**

Append to `tests/test_cli.py` (add imports `from tvhub import wiring`, `from tvhub.cli import main`, and `from stub_justwatch import StubJustWatch` is already imported):

```python
def _cli_play_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str):
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, roku_mode=mode,
    )
    hub.startup()
    with hub.database.connect() as conn:
        library.find_or_create_film(
            conn, title="Night of the Living Dead", year=1968, tmdb_id=10331,
            letterboxd_slug="night-of-the-living-dead",
        )
    hub.film_detail("tmdb:10331")
    monkeypatch.setattr(wiring, "hub", lambda config, sandbox: hub)
    config = tmp_path / "config.toml"
    config.write_text(f'db_path = "{(tmp_path / "t.db").as_posix()}"\n', encoding="utf-8")
    return hub, fake, config


def test_play_cli_direct_launches_and_verifies(tmp_path: Path, monkeypatch, capsys) -> None:
    hub, fake, config = _cli_play_fixture(tmp_path, monkeypatch, "direct")
    fake.state = "play"
    fake.calls.clear()
    main(["--config", str(config), "--sandbox", "play", "tmdb:10331"])
    assert "playing ✓" in capsys.readouterr().out
    assert ("POST", "/launch/41468?contentId=675222&mediaType=movie") in fake.calls
    assert hub.current_sessions()["open"]["launch_check"] == "ok"


def test_play_cli_remote_does_not_touch_the_tv_or_record_a_check(
    tmp_path: Path, monkeypatch, capsys
) -> None:
    hub, fake, config = _cli_play_fixture(tmp_path, monkeypatch, "remote")
    fake.calls.clear()
    main(["--config", str(config), "--sandbox", "play", "tmdb:10331"])
    out = capsys.readouterr().out
    assert "remote" in out and "phone" in out
    assert fake.calls == []
    assert hub.current_sessions()["open"]["launch_check"] == "pending"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `pytest tests/test_cli.py -k "play_cli" -v`
Expected: FAIL — `KeyError`/`AttributeError: 'Hub' object has no attribute 'play'` and remote still presses keys (or fails before the assertion).

- [ ] **Step 3: Implement the API cutover**

In `src/tvhub/api.py`:

```python
from .playback import FilmTarget, Launch, TouTvTarget, YouTubeTarget
```

Add one helper near `_page_limit` (or just below the body models):

```python
def _launch_response(launch: Launch, background: BackgroundTasks) -> dict:
    if launch.finish is not None:
        background.add_task(launch.finish)
    return {"plan": launch.plan, "session_id": launch.session_id, "action": launch.action}
```

Replace the three routes:

```python
    @app.post("/api/films/{film_id}/play")
    def play(film_id: int, body: PlayBody, background: BackgroundTasks) -> dict:
        return _launch_response(
            hub.start(FilmTarget(film_id, body.service_id, body.kind)), background
        )
```

```python
    @app.post("/api/toutv/titles/{kind}/{slug}/launch")
    def toutv_launch(
        kind: Literal["film", "serie"], slug: str, background: BackgroundTasks
    ) -> dict:
        return _launch_response(hub.start(TouTvTarget(kind, slug)), background)
```

```python
    @app.post("/api/youtube/videos/{video_id}/launch")
    def youtube_launch(video_id: str, background: BackgroundTasks) -> dict:
        return _launch_response(hub.start(YouTubeTarget(video_id)), background)
```

- [ ] **Step 4: Implement the CLI cutover**

In `src/tvhub/cli/play.py`, import `FilmTarget`:

```python
from ..playback import FilmTarget
```

Replace the body after `plan = plans[0]`:

```python
    launch = hub.start(FilmTarget(film["id"], plan["service_id"], kind))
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
```

- [ ] **Step 5: Delete the old Hub and Playback methods**

In `src/tvhub/core.py`:

- Replace the `# --- playback ---` block consisting of `play`, `ecp_action`, `post_launch`, `verify_launch` with only `start` and `record_launch_check`:

```python
    # --- playback ------------------------------------------------------------

    def start(self, target: LaunchTarget) -> Launch:
        return self._playback.start(target)

    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> dict:
        return self._playback.record_launch_check(session_id, ok, position_s, duration_s, link_source)
```

- Delete `launch_toutv` and `launch_youtube` entirely.
- Remove imports that become unused (`Plan`, `PlanKind`, `TouTvKind`, `launch_params` if unused — check with the linter/typecheck; `Plan` may still be used by type annotations in core? Search before removing).

In `src/tvhub/playback.py`, delete the temporary `Playback.play` method added in Task 1.

- [ ] **Step 6: Migrate `tests/test_core.py`**

Add to imports:

```python
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    FilmTarget,
    press_post_launch_key,
)
```

Add helpers next to `film_id`:

```python
def start_session(hub: Hub, film_id: int, service_id: str = "tubi", kind: str = "open") -> int:
    launch = hub.start(FilmTarget(film_id, service_id, kind))
    assert launch.session_id is not None
    return launch.session_id
```

Apply these mechanical replacements for every remaining `hub.play(...)`:

- `session_id, plan = hub.play(fid, service, kind)` → `launch = hub.start(FilmTarget(fid, service, kind)); session_id, plan = launch.session_id, launch.plan` (or `launch.session_id`/`launch.plan` where only one is used).
- `session_id, _ = hub.play(film_id(hub), "tubi", "open")` → `session_id = start_session(hub, film_id(hub))` (adjust service/kind where different).
- `hub.play(...)` with ignored return → `hub.start(FilmTarget(...))`.
- `with pytest.raises(NotFound): hub.play(999, ...)` → `hub.start(FilmTarget(999, "tubi", "open"))`; same for the `Conflict` case with `"netflix"`.

For the post-launch / verification tests, replace `hub.play(...)` + `hub.post_launch(plan)` with `launch = hub.start(FilmTarget(fid, "prime", "deep_link"))` + `launch.finish()`, and update exact assertions:

- `test_play_deep_link_launches_and_creates_session`: use `launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))`; assert `launch.session_id is not None`; keep the session assertions.
- `test_play_disney_deep_link_repeats_select_while_player_stays_closed`: `launch = hub.start(...)`; `launch.finish()`; change `assert len(sleeps) == 1 + rule.post_launch_attempts * round(...)` to `assert len(sleeps) == 2 + rule.post_launch_attempts * round(...)` (the extra sleep is `VERIFY_DELAY_S`).
- `test_play_returns_before_prime_post_launch_steps`: `launch = hub.start(...)`; assert `launch.finish is not None`; replace `hub.post_launch(plan)` with `launch.finish()`; keep the keypress assertion.
- `test_play_prime_presses_post_launch_key`: `launch = hub.start(...)`; `launch.finish()`; expected `fake.calls` becomes the existing list plus `("GET", "/query/active-app")`, `("GET", "/query/media-player")`; expected `sleeps` becomes `[rule.post_launch_settle_s, POST_LAUNCH_PLAYER_POLL_S, VERIFY_DELAY_S]`.
- `test_play_prime_skips_key_when_player_already_playing`: `launch = hub.start(...)`; `launch.finish()`; `fake.calls` becomes `[launch POST, ("GET","/query/active-app"), ("GET","/query/media-player"), ("GET","/query/active-app"), ("GET","/query/media-player")]`; `sleeps == [rule.post_launch_settle_s, VERIFY_DELAY_S]`.
- `test_play_prime_waits_for_channel_then_settles_before_key`: `launch.finish()`; `sleeps` gains `VERIFY_DELAY_S` at the end; `fake.calls` gains `("GET","/query/active-app")`, `("GET","/query/media-player")` at the end.
- `test_play_prime_stops_pressing_key_once_player_opens`: media-player call count `4` → `5`; `sleeps` gains `VERIFY_DELAY_S`.
- `test_play_prime_presses_again_when_polls_stay_close`: media-player call count `polls_per_attempt + 4` → `polls_per_attempt + 5`; `sleeps` gains `VERIFY_DELAY_S`.
- `test_play_prime_stops_pressing_key_at_max_attempts`: media-player call count `polls * 3 + 1` → `polls * 3 + 2`; `sleeps` gains `VERIFY_DELAY_S`.
- `test_transient_media_player_error_does_not_stop_retries`: replace `_, plan = hub.play(...); hub.post_launch(plan)` with `launch = hub.start(FilmTarget(fid, "prime", "deep_link")); launch.finish()`; warning count stays 2.
- `test_play_prime_skips_key_when_channel_never_activates`: `launch = hub.start(...)`; `launch.finish()`; active-app count gains 1 (`+ 2` instead of `+ 1`); `sleeps` gains `VERIFY_DELAY_S` at the end; keep status/keypress/warning assertions.
- `test_verify_launch_success_records_progress`: `launch = hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))`; set fake state/position/duration; `assert launch.finish() is True`; keep sleeps/session assertions.
- `test_verify_launch_failure_when_tv_left_the_app`: `launch = hub.start(...)`; `fake.active = None`; `assert launch.finish() is False`.
- `test_verify_launch_failure_when_tv_unreachable`: `launch = hub.start(...)`; `fake.down = True`; `assert launch.finish() is False`.
- `test_verify_launch_accepts_none_duration`: `launch = hub.start(FilmTarget(film_id(hub), "prime", "deep_link"))`; set fake state/position/duration; `assert launch.finish() is True`; assert `sleeps[-1] == VERIFY_DELAY_S`.

- [ ] **Step 7: Migrate `tests/test_remote_mode.py`**

Import `FilmTarget, TouTvTarget` from `tvhub.playback` plus the timing constants from `tvhub.playback`. Replace:

- `test_play_returns_action_without_launching`: `launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))`; `action = launch.action`; assert `fake.calls == []`, channel, params, `post_launch is None`, `verify_delay_s == VERIFY_DELAY_S`, `channel_timeout_s == POST_LAUNCH_CHANNEL_TIMEOUT_S`, `channel_poll_s == POST_LAUNCH_POLL_INTERVAL_S`, `player_poll_s == POST_LAUNCH_PLAYER_POLL_S`, and `hub.session(launch.session_id)["launch_check"] == "pending"`.
- `test_open_plan_has_no_params`: `launch = hub.start(FilmTarget(film_id(hub), "tubi", "open"))`; `assert launch.action["params"] is None`.
- `test_record_launch_check`: `launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))`; record with `launch.session_id`; second `start(... "open")` for the failed check.
- `test_remote_context`: replace `hub.play(...)` with `hub.start(FilmTarget(...))`.
- `test_toutv_launch_returns_action`: `launch = hub.start(TouTvTarget("film", title["slug"]))`; assert `launch.action["params"]`, `launch.action["post_launch"] is None`, `launch.action["verify_delay_s"] == VERIFY_DELAY_S`, `launch.session_id is not None`, `fake.calls == []`.
- Add `test_toutv_series_launch_has_no_session`: same with `"serie"`; assert `launch.session_id is None` and `launch.action["verify_delay_s"] is None`.
- `test_direct_mode_still_launches`: `hub.start(FilmTarget(fid, "tubi", "deep_link"))`.
- `test_play_response_has_action`: also assert `set(body) == {"plan", "session_id", "action"}` and `body["action"]["verify_delay_s"] == VERIFY_DELAY_S`; keep `fake.calls == []`.

- [ ] **Step 8: Migrate `tests/test_api.py`, `tests/test_youtube_hub.py`**

`tests/test_api.py`:

- `test_play_runs_verification_then_log`: after `r = client.post(...)`, assert `set(r.json()) == {"plan", "session_id", "action"}` and `r.json()["action"] is None`.
- `test_film_detail_stores_toutv_deep_link_and_play_creates_session`: replace `sid, plan = hub.play(film_id, "toutv", "deep_link")` with `launch = hub.start(FilmTarget(film_id, "toutv", "deep_link"))`; assert `launch.plan.content_id == "night-of-the-living-dead"`; use `launch.session_id` in `library.get_session`.
- `test_toutv_launch_sends_film_as_movie`: assert response body has `session_id` not None and `plan.content_id`; change the exact `fake.calls` assertion to `assert [c for c in fake.calls if c[0] == "POST"] == [launch]` (background verification adds GETs).
- `test_toutv_launch_sends_series_as_series`: assert response body `session_id is None` and `plan.content_id == "antigang"`; the existing `fake.calls` assertion can stay (no session, no post key).
- `test_toutv_launch_same_slug_dispatches_by_kind`: change the exact `fake.calls` assertion to inspect POSTs:
  ```python
  assert [c for c in fake.calls if c[0] == "POST"] == [
      ("POST", "/launch/634176?contentId=shared&mediaType=movie"),
      ("POST", "/launch/634176?contentId=shared&mediaType=series"),
  ]
  ```

`tests/test_youtube_hub.py`:

- `test_youtube_launch_deep_links_837_as_movie`: replace `assert r.json() == {"video_id": "dQw4w9WgXcQ"}` with:
  ```python
  body = r.json()
  assert body["session_id"] is None
  assert body["action"] is None
  assert body["plan"]["content_id"] == "dQw4w9WgXcQ"
  ```
- `test_youtube_launch_remote_carries_post_launch_action`: assert `r.json()["session_id"] is None`, `action["verify_delay_s"] is None`, `action["channel_timeout_s"] == POST_LAUNCH_CHANNEL_TIMEOUT_S`, `action["channel_poll_s"] == POST_LAUNCH_POLL_INTERVAL_S`, `action["player_poll_s"] == POST_LAUNCH_PLAYER_POLL_S`; keep the `post_launch` assertion.

- [ ] **Step 9: Run the backend checks**

Run: `pytest tests/test_playback_start.py tests/test_core.py tests/test_remote_mode.py tests/test_api.py tests/test_youtube_hub.py tests/test_cli.py -q`
Expected: all pass.

- [ ] **Step 10: Commit**

```bash
git add src/tvhub/playback.py src/tvhub/core.py src/tvhub/api.py src/tvhub/cli/play.py \
  tests/test_core.py tests/test_remote_mode.py tests/test_api.py tests/test_youtube_hub.py tests/test_cli.py
git commit -m "refactor: route API and CLI playback through Hub.start (#207, #201)"
```

---

### Task 3: Frontend action timings and `runLaunch`

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/lib/launch.ts`
- Modify: `frontend/src/lib/launch.test.ts`

**Interfaces:**
- Consumes: backend `LaunchResult` `{plan, session_id, action}` and action timing fields from Task 2.
- Produces:
  - `api.Plan`, `api.EcpAction` (with optional timing fields), `api.LaunchResult`.
  - `api.play`, `api.toutvLaunch`, `api.youtubeLaunch` all return `LaunchResult`.
  - `launch.FALLBACK_TIMING`, `launch.timingOf`, `launch.runLaunch(roku, res, sleep)`.
  - `waitForChannel` and `verify` accept an optional timing argument; `pressPostLaunchKey` accepts an optional `playerPollMs`.

- [ ] **Step 1: Write the failing launch tests**

In `frontend/src/lib/launch.test.ts`:

- Replace the import line with:
  ```ts
  import { FALLBACK_TIMING, pressPostLaunchKey, runAction, runLaunch, verify, waitForChannel } from './launch';
  import type { LaunchResult, Plan } from './api';
  ```
- Change `expect(sleeps).toEqual([VERIFY_DELAY_MS]);` to `expect(sleeps).toEqual([FALLBACK_TIMING.verify_delay_s * 1000]);`.
- Append tests:

```ts
const plan: Plan = {
  service_id: 'tubi',
  service_name: 'Tubi',
  kind: 'deep_link',
  channel_id: '13',
  content_id: null,
  media_type: null,
  post_launch_key: null,
  link_source: null,
};

describe('action timings and runLaunch', () => {
  it('waitForChannel uses the timing supplied by the action', async () => {
    const sleeps: number[] = [];
    const { roku, activeCalls } = fakeRoku({ active: [null, '13'], states: ['close'] });
    expect(
      await waitForChannel(roku, '13', async (ms) => { sleeps.push(ms); }, {
        channelTimeoutMs: 1000,
        channelPollMs: 250,
      }),
    ).toBe(true);
    expect(sleeps).toEqual([250]);
    expect(activeCalls).toHaveLength(2);
  });

  it('verify uses the verify delay supplied by the action', async () => {
    const sleeps: number[] = [];
    const { roku } = fakeRoku({ active: ['13'], states: ['play'] });
    await verify(roku, '13', async (ms) => { sleeps.push(ms); }, { verifyDelayMs: 1234 });
    expect(sleeps).toEqual([1234]);
  });

  it('runAction feeds the action timings into the channel and player polls', async () => {
    const sleeps: number[] = [];
    const { roku, keys } = fakeRoku({ active: [null, '13'], states: ['close', 'play'] });
    await runAction(
      roku,
      {
        channel_id: '13',
        params: null,
        post_launch: { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 },
        channel_timeout_s: 2,
        channel_poll_s: 0.25,
        player_poll_s: 0.1,
      },
      async (ms) => { sleeps.push(ms); },
    );
    expect(keys).toEqual(['Select']);
    expect(sleeps).toEqual([250]);
  });

  it('runLaunch runs the action and returns null without a session', async () => {
    const { roku, keys, launches } = fakeRoku({ active: ['13'], states: ['close', 'play'] });
    const res: LaunchResult = {
      plan,
      session_id: null,
      action: {
        channel_id: '13',
        params: null,
        post_launch: { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 },
      },
    };
    expect(await runLaunch(roku, res, noSleep)).toBeNull();
    expect([launches, keys]).toEqual([['13'], ['Select']]);
  });

  it('runLaunch verifies and returns the check when there is a session', async () => {
    const { roku } = fakeRoku({ active: ['13'], states: ['play'] });
    const res: LaunchResult = {
      plan,
      session_id: 5,
      action: {
        channel_id: '13',
        params: null,
        post_launch: null,
        verify_delay_s: 2,
      },
    };
    expect(await runLaunch(roku, res, noSleep)).toEqual({ ok: true, position_s: 10, duration_s: 100 });
  });
});
```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd frontend && npm test -- launch.test.ts`
Expected: FAIL — `runLaunch`/`timingOf` not exported; the action-timing tests fail because the functions ignore timing.

- [ ] **Step 3: Update `api.ts` types and calls**

In `frontend/src/lib/api.ts`:

```ts
export type PostLaunch = { key: string; settle_s: number; attempts: number; retry_s: number };
export type EcpAction = {
  channel_id: string;
  params: Record<string, string> | null;
  post_launch: PostLaunch | null;
  verify_delay_s?: number | null;
  channel_timeout_s?: number;
  channel_poll_s?: number;
  player_poll_s?: number;
};
export type LaunchResult = {
  plan: Plan;
  session_id: number | null;
  action: EcpAction | null;
};
```

Change the three calls:

```ts
  play: (filmId: number, plan: Plan) =>
    call<LaunchResult>('POST', `/api/films/${filmId}/play`, {
      service_id: plan.service_id,
      kind: plan.kind,
    }),
```

```ts
  toutvLaunch: (kind: TouTvKind, slug: string) =>
    call<LaunchResult>('POST', `/api/toutv/titles/${kind}/${encodeURIComponent(slug)}/launch`),
```

```ts
  youtubeLaunch: (videoId: string) =>
    call<LaunchResult>('POST', `/api/youtube/videos/${encodeURIComponent(videoId)}/launch`),
```

- [ ] **Step 4: Implement timing plumbing and `runLaunch` in `launch.ts`**

Replace the top of `frontend/src/lib/launch.ts` through the `PLAYING` line with:

```ts
import type { EcpAction, LaunchResult, PostLaunch } from './api';
import { RokuError, type RokuClient } from './roku';

export type Sleep = (ms: number) => Promise<void>;

/** Fallbacks for one release, used only when an older backend omits the action timing fields. */
export const FALLBACK_TIMING = {
  verify_delay_s: 8,
  channel_timeout_s: 15,
  channel_poll_s: 0.5,
  player_poll_s: 1,
};

type Timing = {
  verifyDelayMs: number;
  channelTimeoutMs: number;
  channelPollMs: number;
  playerPollMs: number;
};

const DEFAULT_TIMING: Timing = {
  verifyDelayMs: FALLBACK_TIMING.verify_delay_s * 1000,
  channelTimeoutMs: FALLBACK_TIMING.channel_timeout_s * 1000,
  channelPollMs: FALLBACK_TIMING.channel_poll_s * 1000,
  playerPollMs: FALLBACK_TIMING.player_poll_s * 1000,
};

export function timingOf(a: EcpAction): Timing {
  return {
    verifyDelayMs: (a.verify_delay_s ?? FALLBACK_TIMING.verify_delay_s) * 1000,
    channelTimeoutMs: (a.channel_timeout_s ?? FALLBACK_TIMING.channel_timeout_s) * 1000,
    channelPollMs: (a.channel_poll_s ?? FALLBACK_TIMING.channel_poll_s) * 1000,
    playerPollMs: (a.player_poll_s ?? FALLBACK_TIMING.player_poll_s) * 1000,
  };
}

const PLAYING = new Set(['play', 'pause', 'buffer']);
```

Change `waitForChannel` to accept an optional timing:

```ts
export async function waitForChannel(
  roku: RokuClient,
  channelId: string,
  sleep: Sleep,
  timing: Pick<Timing, 'channelTimeoutMs' | 'channelPollMs'> = DEFAULT_TIMING,
): Promise<boolean> {
  const polls = Math.round(timing.channelTimeoutMs / timing.channelPollMs);
  for (let i = 0; i <= polls; i++) {
    const active = await roku.activeApp().catch(() => null);
    if (active?.id === channelId) return true;
    if (i < polls) await sleep(timing.channelPollMs);
  }
  return false;
}
```

Change `pressPostLaunchKey` to accept `playerPollMs`:

```ts
export async function pressPostLaunchKey(
  roku: RokuClient,
  p: PostLaunch,
  sleep: Sleep,
  playerPollMs: number = DEFAULT_TIMING.playerPollMs,
): Promise<void> {
  const state = async () => (await roku.mediaPlayer().catch(() => null))?.state;
  const initial = await state();
  if (initial !== undefined && initial !== 'close') return;
  const polls = p.retry_s > 0 ? Math.max(1, Math.ceil((p.retry_s * 1000) / playerPollMs)) : 1;
  for (let a = 0; a < p.attempts; a++) {
    await roku.keypress(p.key);
    for (let i = 0; i < polls; i++) {
      if (p.retry_s > 0) await sleep(playerPollMs);
      const s = await state();
      if (s !== undefined && s !== 'close') return;
    }
  }
}
```

Update `runAction`, add `runLaunch`, and update `verify`:

```ts
export async function runAction(roku: RokuClient, a: EcpAction, sleep: Sleep): Promise<void> {
  const timing = timingOf(a);
  await roku.launch(a.channel_id, a.params);
  if (!a.post_launch) return;
  try {
    if (!(await waitForChannel(roku, a.channel_id, sleep, timing))) return;
    if (a.post_launch.settle_s) await sleep(a.post_launch.settle_s * 1000);
    await pressPostLaunchKey(roku, a.post_launch, sleep, timing.playerPollMs);
  } catch (e) {
    if (!(e instanceof RokuError)) throw e;
    console.warn('post-launch key failed', e);
  }
}

export async function runLaunch(roku: RokuClient, res: LaunchResult, sleep: Sleep) {
  const action = res.action;
  if (!action) return null;
  await runAction(roku, action, sleep);
  if (res.session_id == null) return null;
  return verify(roku, action.channel_id, sleep, timingOf(action));
}

export async function verify(
  roku: RokuClient,
  channelId: string,
  sleep: Sleep,
  timing: Pick<Timing, 'verifyDelayMs'> = DEFAULT_TIMING,
) {
  await sleep(timing.verifyDelayMs);
  try {
    const [active, media] = [await roku.activeApp(), await roku.mediaPlayer()];
    const ok = active?.id === channelId && PLAYING.has(media.state);
    return { ok, position_s: ok ? media.position_s : null, duration_s: ok ? media.duration_s : null };
  } catch {
    return { ok: false, position_s: null, duration_s: null };
  }
}
```

- [ ] **Step 5: Run the launch tests**

Run: `cd frontend && npm test -- launch.test.ts`
Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/launch.ts frontend/src/lib/launch.test.ts
git commit -m "feat: send launch timings in the action and run launches through runLaunch"
```

---

### Task 4: Frontend `tv.ts` uses one `runLaunch` path

**Files:**
- Modify: `frontend/src/lib/tv.ts`
- Modify: `frontend/src/lib/tv.test.ts`

**Interfaces:**
- Consumes: `LaunchResult` from `api.ts`, `runLaunch` from `launch.ts`.
- Produces: native `play`, `toutvLaunch`, `youtubeLaunch` all go through `nativeLaunch`; native runs the action when present and posts `/launch-check` when `session_id` is set.

- [ ] **Step 1: Update the tests to fail**

In `frontend/src/lib/tv.test.ts`:

- Replace the launch mock:
  ```ts
  const launchMock = vi.hoisted(() => ({ runLaunch: vi.fn() }));
  vi.mock('./launch', () => launchMock);
  ```
- Replace the imports from `./api` to include `LaunchResult` and `Plan` (keep `Plan`, `Session`): no change needed unless the test needs `LaunchResult`.
- In `beforeEach`, replace:
  ```ts
  launchMock.runAction.mockResolvedValue(undefined);
  launchMock.verify.mockResolvedValue({ ok: true, position_s: 1, duration_s: 2 });
  ```
  with:
  ```ts
  launchMock.runLaunch.mockResolvedValue({ ok: true, position_s: 1, duration_s: 2 });
  ```
- Rewrite `play runs the ECP action, verifies it, and reports the result` to mock `runLaunch` and assert the response passed through:
  ```ts
  it('play runs the returned action and reports the verification result', async () => {
    setTv();
    const action = { channel_id: '41468', params: { contentId: 'abc' }, post_launch: null };
    const resBody = { plan, session_id: 1, action };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/api/films/7/play')) return json(resBody);
      if (url.endsWith('/api/sessions/1')) return json(session());
      if (url.endsWith('/api/sessions/1/launch-check')) return json(session({ launch_check: 'ok' }));
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSession = vi.fn();
    await tv.play(7, plan, onSession);
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(launchMock.runLaunch.mock.calls[0][1]).toEqual(resBody);
    const checkCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/launch-check'))!;
    expect(JSON.parse((checkCall[1] as RequestInit).body as string)).toEqual({
      ok: true, position_s: 1, duration_s: 2, link_source: 'auto',
    });
    expect(onSession).toHaveBeenLastCalledWith(expect.objectContaining({ id: 1 }));
  });
  ```
- In `play still marks the session failed...`: change `launchMock.runAction.mockRejectedValue(...)` to `launchMock.runLaunch.mockRejectedValue(...)`; change `expect(launchMock.verify).not.toHaveBeenCalled()` to `expect(launchMock.runLaunch).toHaveBeenCalledOnce()`.
- In `play returns without launching when the direct-mode backend already launched`: response becomes `json({ plan, session_id: 1, action: null })`; assert `expect(launchMock.runLaunch).not.toHaveBeenCalled()`.
- Rewrite `toutvLaunch runs the returned ECP action` to the new response and no session:
  ```ts
  it('toutvLaunch runs the returned action and reports no session', async () => {
    setTv();
    const action = { channel_id: '634176', params: { contentId: 'slug', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: null, action };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(resBody)));
    launchMock.runLaunch.mockResolvedValue(null);
    await tv.toutvLaunch('film', 'slug');
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(launchMock.runLaunch.mock.calls[0][1]).toEqual(resBody);
  });
  ```
- Add a test for a TOU.TV film session and a YouTube no-session launch:
  ```ts
  it('toutvLaunch reports the launch check when the response has a session', async () => {
    setTv();
    const action = { channel_id: '634176', params: { contentId: 'slug', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: 2, action };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/api/toutv/titles/film/slug/launch')) return json(resBody);
      if (url.endsWith('/api/sessions/2')) return json(session({ id: 2 }));
      if (url.endsWith('/api/sessions/2/launch-check')) return json(session({ id: 2, launch_check: 'ok' }));
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    launchMock.runLaunch.mockResolvedValue({ ok: true, position_s: 3, duration_s: 4 });
    await tv.toutvLaunch('film', 'slug');
    const checkCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/launch-check'))!;
    expect(JSON.parse((checkCall[1] as RequestInit).body as string)).toEqual({
      ok: true, position_s: 3, duration_s: 4, link_source: 'auto',
    });
  });

  it('youtubeLaunch runs the action and does not post a launch check', async () => {
    setTv();
    const action = { channel_id: '837', params: { contentId: 'vid', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: null, action };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/api/youtube/videos/vid/launch')) return json(resBody);
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    launchMock.runLaunch.mockResolvedValue(null);
    await tv.youtubeLaunch('vid');
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/launch-check'))).toBe(false);
  });
  ```

- [ ] **Step 2: Run them to verify they fail**

Run: `cd frontend && npm test -- tv.test.ts`
Expected: FAIL — `launchMock.runLaunch` is not a function / `tv.ts` still calls `runAction` and `verify`.

- [ ] **Step 3: Implement `nativeLaunch` in `tv.ts`**

Change imports:

```ts
import {
  api,
  type EcpAction,
  type LaunchResult,
  type NowPlaying,
  type Plan,
  type RemoteApp,
  type Session,
  type TouTvKind,
  type TvState,
} from './api';
```

```ts
import { runLaunch } from './launch';
```

Replace `browserPlay`, `nativePlay`, and add `nativeLaunch`:

```ts
async function browserPlay(filmId: number, plan: Plan, onSession: (s: Session) => void): Promise<void> {
  const res = await api.play(filmId, plan);
  if (res.session_id == null) return;
  let session = await api.session(res.session_id);
  onSession(session);
  while (session.launch_check === 'pending') {
    await sleep(POLL_MS);
    session = await api.session(res.session_id);
    onSession(session);
  }
}

async function nativeLaunch(res: LaunchResult, onSession?: (s: Session) => void): Promise<void> {
  if (res.session_id != null && onSession) onSession(await api.session(res.session_id));
  if (!res.action) return; // direct-mode backend already launched
  let check = { ok: false, position_s: null as number | null, duration_s: null as number | null };
  try {
    check = (await withTv((r) => runLaunch(r, res, sleep))) ?? check;
  } finally {
    if (res.session_id != null) {
      const updated = await api.launchCheck(res.session_id, {
        ...check,
        link_source: res.plan.link_source ?? null,
      });
      onSession?.(updated);
    }
  }
}

async function nativePlay(
  filmId: number,
  plan: Plan,
  onSession: (s: Session) => void,
): Promise<void> {
  const res = await api.play(filmId, plan); // session is recorded server-side first
  await nativeLaunch(res, onSession);
}
```

Replace `toutvLaunch` and `youtubeLaunch` native branches:

```ts
  async toutvLaunch(kind: TouTvKind, slug: string): Promise<void> {
    if (!isNative()) {
      await api.toutvLaunch(kind, slug);
      return;
    }
    await nativeLaunch(await api.toutvLaunch(kind, slug));
  },

  async youtubeLaunch(videoId: string): Promise<void> {
    if (!isNative()) {
      await api.youtubeLaunch(videoId);
      return;
    }
    await nativeLaunch(await api.youtubeLaunch(videoId));
  },
```

Remove the now-unused `EcpAction` import if TypeScript reports it unused (`npm run check` will tell).

- [ ] **Step 4: Run the tv tests and type check**

Run: `cd frontend && npm test -- tv.test.ts && npm run check`
Expected: all pass, no type errors.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/tv.ts frontend/src/lib/tv.test.ts
git commit -m "refactor: phone runs every launch through nativeLaunch/runLaunch"
```

---

### Task 5: Full verification and emulator smoke test

**Files:** none (verification only).

- [ ] **Step 1: Run the affected Python modules**

Run: `pytest tests/test_playback_start.py tests/test_core.py tests/test_remote_mode.py tests/test_api.py tests/test_youtube_hub.py tests/test_cli.py -q`
Expected: all pass.

- [ ] **Step 2: Run the frontend checks**

Run: `cd frontend && npm run check && npm test`
Expected: type check clean, all vitest suites pass.

- [ ] **Step 3: Runtime smoke test in the emulator**

Build a debug APK and launch the app against the backend:

```bash
cd frontend/android && ./gradlew assembleDebug
cd ../..
pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk
```

Check in the app: start a film, a TOU.TV film and a YouTube video. Confirm the film and TOU.TV film reach `launch_check=ok` (or `failed` only when the TV cannot verify), the YouTube video has no session, and no route reads `hub.remote` outside `core.py`/`playback.py`.

- [ ] **Step 4: Commit only if step 1-3 required fixes**

Otherwise no commit; report the verification results.
