# Issue #117 Structural Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Land the four structural refactors from issue #117 (three code changes + one no-op close).

**Architecture:** Split the `Hub` god object into two focused modules (`playback.py`, `remote.py`) behind a delegating facade; collapse two divergent exclusion SQL queries into one parameterized function; move a hardcoded taste-summary string into `RecommendConfig`.

**Tech Stack:** Python 3.13, SQLite (local + Turso via libsql), pytest.

**Spec:** https://github.com/MatthieuGagne/tvhub/issues/117

## Global Constraints

- All work on `master`; run the app/tests with the venv: `./.venv/Scripts/python.exe -m pytest`.
- pytest config: `testpaths = ["tests"]`, `pythonpath = ["tests"]` (stubs importable as `stub_tmdb`, `fake_roku`, etc.).
- Refactors are behavior-preserving: the existing `tests/test_core.py` (942 lines), `tests/test_seen_session.py`, `tests/test_recommend.py`, `tests/test_config.py` are the spec. Do NOT change assertions except the import-path updates explicitly listed.
- No new public API surface; `Hub` method signatures must not change (they are the API layer's contract — `src/tvhub/api.py` calls them by name).
- Item #2 (TMDB poster refetch) is **closed as superseded — no code change**. It is already fixed by the in-memory `self._posters` dict (`recommend.py` `_fill_meta`/`_fetch_poster`) plus the persisted `film.poster_url` column. Do not add `poster_url` to `FilmMeta`/`tmdb_meta`.

---

## Task 1: Split `Hub` into `playback.py` + `remote.py`

**Files:**
- Create: `src/tvhub/playback.py`
- Create: `src/tvhub/remote.py`
- Modify: `src/tvhub/core.py`
- Modify: `src/tvhub/cli/probe.py:7`
- Modify: `tests/test_core.py:8-26`

**Interfaces:**
- Produces:
  - `playback.wait_for_channel(roku: Roku, channel_id: str, *, sleep: Callable[[float], None]) -> bool`
  - `playback.press_post_launch_key(roku: Roku, key: str, *, attempts: int, retry_s: float, sleep: Callable[[float], None]) -> None`
  - `playback.Playback(db, roku, now, sleep, remote)` with methods `play`, `ecp_action`, `post_launch`, `verify_launch`, `record_launch_check`
  - `remote.Remote(db, roku, remote)` with methods `press`, `remote_apps`, `app_icon`, `launch_app`, `remote_context`, `now_playing`
- Consumes: `library`, `resolver.plan_for`/`rule_for`, `roku.Roku`/`RokuError`/`is_remote_key`, `errors.Conflict`/`NotFound`/`RemoteModeDisabled`, `models.Plan`/`PlanKind`.

> This is a pure move. The intermediate state (functions in both `core.py` and the new modules) is broken, so **commit once at the end of the task**, not mid-move.

### Step 1: Create `src/tvhub/playback.py`

Move the playback/launch lifecycle out of `core.py` verbatim (bodies below are the current `core.py` code, unchanged except `self._db()` → `self.db()`).

```python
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
```

### Step 2: Create `src/tvhub/remote.py`

```python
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
```

### Step 3: Rewire `src/tvhub/core.py`

- Add imports at the top:
  ```python
  from .playback import Playback
  from .remote import Remote
  ```
- In `Hub.__init__`, after `self.recommender = ...` (the last assignment), add:
  ```python
        self._playback = Playback(self._db, self.roku, self.now, self.sleep, self.remote)
        self._remote = Remote(self._db, self.roku, self.remote)
  ```
  (`self.remote` is the `@property` on `Hub`; evaluating it here captures the bool, which is constant for the process.)
- Delete the module-level constants `VERIFY_DELAY_S`, `POST_LAUNCH_POLL_INTERVAL_S`, `POST_LAUNCH_CHANNEL_TIMEOUT_S`, `POST_LAUNCH_PLAYER_POLL_S`, `PLAYING_STATES` (now in `playback.py`).
- Delete the module-level functions `wait_for_channel` and `press_post_launch_key` (now in `playback.py`).
- Delete the `Hub` methods `play`, `_launch_params`, `ecp_action`, `post_launch`, `verify_launch`, `record_launch_check`, `press`, `remote_apps`, `app_icon`, `launch_app`, `remote_context`, `now_playing`, `_require_direct`.
- In their place add delegating facade methods (same signatures, same docstrings you deleted):
  ```python
    def play(self, film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]:
        return self._playback.play(film_id, service_id, kind)

    def ecp_action(self, plan: Plan) -> dict:
        return self._playback.ecp_action(plan)

    def post_launch(self, plan: Plan) -> None:
        self._playback.post_launch(plan)

    def verify_launch(self, session_id: int, plan: Plan) -> bool:
        return self._playback.verify_launch(session_id, plan)

    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> dict:
        return self._playback.record_launch_check(session_id, ok, position_s, duration_s, link_source)

    def press(self, key: str) -> None:
        self._remote.press(key)

    def remote_apps(self) -> list[dict]:
        return self._remote.remote_apps()

    def app_icon(self, app_id: str) -> tuple[bytes, str]:
        return self._remote.app_icon(app_id)

    def launch_app(self, app_id: str) -> None:
        self._remote.launch_app(app_id)

    def remote_context(self) -> dict:
        return self._remote.remote_context()

    def now_playing(self) -> dict:
        return self._remote.now_playing()
  ```
- Clean now-unused imports in `core.py`:
  - Remove `import math` (only `press_post_launch_key` used it).
  - Remove `plan_for` from the `from .resolver import (...)` line (only `play` used it; keep `rule_for` — `resolve_channels`, `film_detail`, `launch_toutv`, `launch_youtube` still use it).
  - Remove `is_remote_key` from `from .roku import (...)` (only `press` used it; keep `Roku`, `RokuControlDisabled`, `RokuError`).
  - Remove `PlanKind` from `from .models import (...)` (only `play` used it). Keep `Plan` — `launch_youtube` still constructs one (`core.py:896`).

### Step 4: Update importers of the moved symbols

- `src/tvhub/cli/probe.py:7` — change:
  ```python
  from ..core import press_post_launch_key, wait_for_channel
  ```
  to:
  ```python
  from ..playback import press_post_launch_key, wait_for_channel
  ```
- `tests/test_core.py:8-26` — change the `from tvhub.core import (...)` block so that `POST_LAUNCH_CHANNEL_TIMEOUT_S`, `POST_LAUNCH_PLAYER_POLL_S`, `POST_LAUNCH_POLL_INTERVAL_S`, `VERIFY_DELAY_S`, and `press_post_launch_key` come from `tvhub.playback`, while `Conflict`, `Hub`, `NotFound` remain from `tvhub.core`. Result:
  ```python
  from tvhub.core import Conflict, Hub, NotFound
  from tvhub.playback import (
      POST_LAUNCH_CHANNEL_TIMEOUT_S,
      POST_LAUNCH_PLAYER_POLL_S,
      POST_LAUNCH_POLL_INTERVAL_S,
      VERIFY_DELAY_S,
      press_post_launch_key,
  )
  ```

### Step 5: Run the playback/remote test suite

```bash
./.venv/Scripts/python.exe -m pytest tests/test_core.py -q
```

Expected: all green (the moved behavior is identical). Then run the API/remote tests that also touch these methods:

```bash
./.venv/Scripts/python.exe -m pytest tests/test_api.py tests/test_remote_mode.py tests/test_roku.py tests/test_youtube_hub.py -q
```

### Step 6: Commit

```bash
git add src/tvhub/playback.py src/tvhub/remote.py src/tvhub/core.py src/tvhub/cli/probe.py tests/test_core.py
git commit -m "refactor: split Hub into playback.py and remote.py"
```

---

## Task 2: One parameterized exclusion query

**Files:**
- Modify: `src/tvhub/library.py:405-413` (replace `excluded_keys`)
- Modify: `src/tvhub/recommend.py:609-611` (`_collect_exclusions`)
- Modify: `src/tvhub/seen_session.py` (delete `_excluded`, inline at call site)
- Modify: `tests/test_seen_session.py:165-172` (update the function name in the call)

**Interfaces:**
- Produces: `library.excluded_film_ids(conn, *, include_want: bool = False, include_session_answers: bool = False, include_recommendation_exclusions_after: str | None = None) -> tuple[set[int], set[str]]`
- The two callers pass different flags; the shared core (non-deleted `diary_entry` + `seen_film`) is always included. This preserves each feature's semantics (see Spec decision: "parameterize").

### Step 1: Replace `excluded_keys` in `library.py`

Delete the current `excluded_keys` (lines 405-413) and add:

```python
def excluded_film_ids(
    conn: sqlite3.Connection,
    *,
    include_want: bool = False,
    include_session_answers: bool = False,
    include_recommendation_exclusions_after: str | None = None,
) -> tuple[set[int], set[str]]:
    """tmdb_ids and normalized titles to exclude from discovery.

    The diary (non-deleted) and seen_film sources are always included. Each flag adds one
    feature-specific source:
    - include_want: the watchlist playlist
    - include_session_answers: seen-session answers
    - include_recommendation_exclusions_after: the recommender's TTL exclusions, cutoff `now`
    """
    sources = [
        "SELECT film_id FROM diary_entry WHERE lb_sync_state != 'deleted'",
        "SELECT film_id FROM seen_film",
    ]
    params: list[object] = []
    if include_want:
        sources.append(
            "SELECT e.film_id FROM playlist_entry e JOIN playlist p ON p.id = e.playlist_id "
            "WHERE p.source = 'local' AND p.name = ?"
        )
        params.append(WATCHLIST)
    if include_session_answers:
        sources.append("SELECT film_id FROM seen_session_answer")
    if include_recommendation_exclusions_after is not None:
        sources.append(
            "SELECT film_id FROM recommendation_exclusion "
            "WHERE kind IN ('seen', 'dismissed') OR expires_at IS NULL OR expires_at > ?"
        )
        params.append(include_recommendation_exclusions_after)
    sql = "SELECT f.tmdb_id, f.title FROM film f WHERE f.id IN (" + " UNION ".join(sources) + ")"
    rows = conn.execute(sql, params).fetchall()
    return ({r["tmdb_id"] for r in rows if r["tmdb_id"] is not None}, {plain(r["title"]) for r in rows})
```

`WATCHLIST` and `plain` are already defined/imported in `library.py` (`WATCHLIST = "Watchlist"` at line 18; `from .text import plain` at line 12).

### Step 2: Update the recommend caller

`src/tvhub/recommend.py:609-611` — replace:

```python
    def _collect_exclusions(self) -> tuple[set[int], set[str]]:
        with self._db() as conn:
            return library.excluded_keys(conn, self.now())
```

with:

```python
    def _collect_exclusions(self) -> tuple[set[int], set[str]]:
        with self._db() as conn:
            return library.excluded_film_ids(conn, include_recommendation_exclusions_after=self.now())
```

### Step 3: Update the seen-session caller

`src/tvhub/seen_session.py` — delete `_excluded` (lines 77-89) and change its single call site (`candidates()`, currently `excluded_tmdb, excluded_titles = _excluded(conn)`) to:

```python
    excluded_tmdb, excluded_titles = library.excluded_film_ids(
        conn, include_want=True, include_session_answers=True
    )
```

### Step 4: Update the test that references the old name

`tests/test_seen_session.py:165-172` — rename the test and its call:

```python
def test_excluded_film_ids_skips_both_want_and_not_seen(conn) -> None:
    tmdb = make_tmdb()
    not_seen = seen_session.answer(conn, tmdb, 101, "not_seen", now=NOW)
    want = seen_session.answer(conn, tmdb, 102, "want", now=NOW)
    tmdb_ids, titles = library.excluded_film_ids(conn, include_recommendation_exclusions_after=NOW_ISO)
    assert want["film_id"] != not_seen["film_id"]
    assert 102 not in tmdb_ids and "goodfellas" not in titles
    assert 101 not in tmdb_ids and "casino" not in titles
```

(Keep the assertions: they pin that the recommend-side exclusion does NOT absorb want/not_seen — the behavior the "parameterize" decision protects.)

### Step 5: Run the exclusion tests

```bash
./.venv/Scripts/python.exe -m pytest tests/test_seen_session.py tests/test_recommend.py -q
```

Expected: green, including `test_excluded_film_ids_skips_both_want_and_not_seen` and `test_candidates_excludes_known_films_and_respects_limit`.

### Step 6: Commit

```bash
git add src/tvhub/library.py src/tvhub/recommend.py src/tvhub/seen_session.py tests/test_seen_session.py
git commit -m "refactor: one parameterized exclusion query"
```

---

## Task 3: Move the hardcoded taste summary to config

**Files:**
- Modify: `src/tvhub/config.py` (`RecommendConfig`, `load_config`)
- Modify: `src/tvhub/recommend.py:725-731` (`_build_profile`)
- Modify: `config.example.toml` (document the new key)
- Modify: `tests/test_recommend.py` (add a profile test)
- Modify: `tests/test_config.py` (add a load test)

**Interfaces:**
- Produces: `RecommendConfig.taste_summary: str = ""` (empty default). `_build_profile` appends `self.config.taste_summary` only when non-empty.

### Step 1: Add the field to `RecommendConfig`

In `src/tvhub/config.py`, in the `RecommendConfig` dataclass (after `pool_max_age_days: int = 60`), add:

```python
    taste_summary: str = ""
```

### Step 2: Load it in `load_config`

In `src/tvhub/config.py`, in the `RecommendConfig(...)` construction inside `load_config` (after the `pool_max_age_days=...` line), add:

```python
        taste_summary=str(rec.get("taste_summary", rec_defaults.taste_summary)),
```

### Step 3: Replace the hardcoded prose in `_build_profile`

In `src/tvhub/recommend.py`, replace the `lines.append(...)` block (lines 725-731) with:

```python
        if self.config.taste_summary:
            lines.append(self.config.taste_summary)
        return "\n".join(lines)
```

### Step 4: Document the key in `config.example.toml`

After the `# cooldown_days = 30` line in the commented `# [recommend]` block, add:

```toml
# taste_summary = "Taste summary: rates generously (4 stars is typical; 3 is a mild letdown). Core love is 1970s-90s genre cinema with an auteur's hand: Carpenter, Cronenberg-adjacent body horror, Lynch, the Coens, Scorsese, Tarantino, Kubrick, P.T. Anderson, Verhoeven, Miller. Equally at home in severe art-house (Bergman, von Trier, Kieślowski) and landmark anime (Akira, Ghost in the Shell, Evangelion). Loves gonzo splatter and practical effects (Braindead, Evil Dead II, Battle Royale), muscular action with personality (Mad Max 2, Die Hard, First Blood, John Wick), and sincere crowd-pleasers. Enjoys cheap schlock and B-movies without needing them to be good. Lukewarm on late franchise sequels, sentimental fantasy, and slow, polished modern 'elevated' arthouse/horror (Aftersun, The Lighthouse, It Follows, Ad Astra). Favour bold deep cuts with a distinctive director over safe famous titles."
```

> The exact prose (including the `Taste summary: ` prefix) is the current hardcoded string; copy it verbatim so uncommenting reproduces today's behavior.

### Step 5: Add tests

In `tests/test_recommend.py`, next to `test_profile_uses_diary_ratings_deduped_per_film`, add:

```python
def test_profile_appends_taste_summary_from_config(tmp_path: Path):
    cfg = RecommendConfig(taste_summary="Loves westerns.")
    engine, _, _ = make_engine(tmp_path, FakeLLM([]), config=cfg)
    assert "Loves westerns." in engine._build_profile().splitlines()


def test_profile_omits_taste_summary_when_unset(tmp_path: Path):
    engine, _, _ = make_engine(tmp_path, FakeLLM([]))
    assert not any("Taste summary:" in line for line in engine._build_profile().splitlines())
```

In `tests/test_config.py`, next to `test_slot_gem_alone_keeps_other_slot_defaults`, add:

```python
def test_recommend_taste_summary_loads(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text('[recommend]\ntaste_summary = "Loves westerns."\n', encoding="utf-8")
    cfg = load_config(p)
    assert cfg.recommend.taste_summary == "Loves westerns."
```

(`RecommendConfig` is already imported in `tests/test_recommend.py`; verify `make_engine`, `FakeLLM`, `RecommendConfig` are in scope — they are used by the neighboring tests.)

### Step 6: Run the tests

```bash
./.venv/Scripts/python.exe -m pytest tests/test_recommend.py tests/test_config.py -q
```

Expected: green, including the two new profile tests and the new config test.

### Step 7: Commit

```bash
git add src/tvhub/config.py src/tvhub/recommend.py config.example.toml tests/test_recommend.py tests/test_config.py
git commit -m "refactor: move taste summary to RecommendConfig"
```

---

## Final verification (after all tasks)

```bash
./.venv/Scripts/python.exe -m pytest -q
```

Expected: full suite green. Then update issue #117: mark item #2 closed as superseded, and the other three done (or close the issue once merged).
