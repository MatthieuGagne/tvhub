# Android app (no terminal) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run tvhub on the Pixel 9 as an installed Android app. Its data comes from a tvhub backend on Cloud Run, and the phone drives the Roku itself over the home Wi‑Fi.

**Architecture:** The FastAPI backend gets a `remote` Roku mode and bearer-token auth, and is deployed to Cloud Run against the existing Turso database. The Svelte frontend is wrapped in Capacitor 9. On the phone it sends ECP to the Roku directly through a TypeScript Roku client. In a PC browser it keeps using the backend's Roku endpoints. The backend decides *what* to play; the phone *does* it.

**Tech Stack:** Python 3.13, FastAPI, pytest, uv; Svelte 5, Vite 8, TypeScript, vitest + happy-dom; Capacitor 9, `@capacitor/core` `CapacitorHttp`, `@mhaberler/capacitor-zeroconf-nsd` 5.1.1; Google Cloud Run, Cloud Build, Secret Manager; GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-17-android-app-design.md`

## How this plan iterates

There are seven milestones. Each one ends in a **checkpoint**: something that works and that the user can try on its own. Do not start a milestone before the previous checkpoint has passed on real runtime output. Each checkpoint lists exactly what to run and what to look for.

| # | Milestone | Checkpoint (who / where) |
|---|---|---|
| M1 | Backend remote mode + token | pytest green; local `tvhub serve` in remote mode answers curl with/without token |
| M2 | Backend on Cloud Run | `curl` the Cloud Run URL: health, TMDB film lookup, diary, Letterboxd sync off, recommendation refresh |
| M3 | Frontend: server URL, token, errors | PC browser against local remote-mode backend: settings screen, 401 flow, "Server unreachable" |
| M4 | TypeScript Roku client + discovery logic | `npm test` green (pure logic, no device) |
| M5 | Capacitor shell, data only | APK installed via adb on the Pixel 9: browse, search, diary against Cloud Run |
| M6 | Phone drives the TV | On the Pixel 9: Find TV, remote keys, Play + session, Tou.tv, Now Playing, off-Wi‑Fi message |
| M7 | Release pipeline | GitHub Release APK installs over the M6 build; spec §8 device acceptance run |

## Global Constraints

- Free tier hosting. Cloud Run: minimum instances 0, CPU allocated only during requests, 1 vCPU, 512 MiB, region `northamerica-northeast1`.
- Android: Capacitor 9, `targetSdkVersion 36` set explicitly in `android/app/build.gradle`. `ACCESS_LOCAL_NETWORK` is **never** declared (declaring it at target 36 blocks access).
- Cleartext HTTP allowed (Roku ECP is plain HTTP); `CapacitorHttp` enabled.
- No Kotlin/Java code of our own. No Play Store, no iOS, no offline mode, one user.
- Letterboxd stays on the PC (spec §4.4). The image has no `lbd`, the cloud config has no `[letterboxd]` section, and nothing in the cloud or on the phone calls Letterboxd.
- `roku_mode = "direct"` is the default. Without it set, behaviour and response shapes are identical to today. With no API token configured, no auth check is made.
- Secrets (Turso token, DeepSeek key, TMDB key, app token) never go in git or chat. The backend gets them from Secret Manager; the phone stores the app token in its local settings.
- Use `pwsh`, never `powershell`. Run backend tests with `uv run pytest`, frontend checks with `npm run check` and `npm test` in `frontend/`.
- adb: `~/tools/platform-tools/adb.exe`. Android SDK: `~/AppData/Local/Android/Sdk`. JDK: `C:/Program Files/Microsoft/jdk-25.0.3.9-hotspot` (if Gradle rejects JDK 25, install Microsoft JDK 21 and set `JAVA_HOME` for the Android build only).
- No local Docker or gcloud. Images are built by Cloud Build; one-time GCP setup runs in **Cloud Shell** in the browser.

## Spec deviations (decided here; flag to the user at plan review)

The spec leaves gaps that block remote mode. This plan closes them as follows:

1. **Launch verification.** Today the backend runs `verify_launch` in the background, and the frontend polls `launch_check` until it is no longer `pending`. In remote mode the backend cannot see the TV, so that loop would never end. New endpoint: `POST /api/sessions/{id}/launch-check` with body `{ok, position_s, duration_s, link_source}`. The phone runs the verification and reports the result.
2. **Post-launch key** (the profile pickers on Prime and Crave). The remote-mode action includes `post_launch: {key, settle_s, attempts, retry_s}`, and the phone runs the same wait-and-press sequence as `core.press_post_launch_key`.
3. **App ordering and Now Playing film match** both need the database. New endpoint `GET /api/remote/context`, available in both modes, returns `{subscribed_channels: [...], open_session: {...} | null}`.
4. **Health in remote mode** returns `{"tv": "remote"}`. The phone reports TV state from its own probe.
5. **Disabled endpoints** return `409 {"error": "remote_mode"}`.
6. **Letterboxd sync off in the cloud.** Since #54 only `LetterboxdSync` uses `lbd`, and only when `[letterboxd] sync = true`. The cloud config leaves it out, so `Hub.lb_sync` is `None`: startup and the post-log background sync are no-ops, and `POST /api/letterboxd/sync` returns `409 sync_disabled`. The PC (`sync = true`) copies phone-logged entries at its next startup, log or "Sync now".
7. **Subnet scan with no cached IP.** There is no native API that gives the phone's own IP, so the scan tries the cached Roku's /24, then the /24s of any mDNS addresses, then `192.168.1`, `192.168.0` and `10.0.0`.
8. **Roku app icons.** The WebView origin is `https://localhost`, so `<img src="http://…:8060/…">` is blocked as mixed content. Icons are fetched with `CapacitorHttp` as blobs and turned into `data:` URLs.

## File Structure

| File | Responsibility | Change |
|---|---|---|
| `src/tvhub/config.py` | Config | `roku_mode`, `api_token` (from `TVHUB_API_TOKEN`) |
| `src/tvhub/errors.py` | Shared exceptions | `RemoteModeDisabled` |
| `src/tvhub/core.py` | `Hub` | remote branches in `startup`, `play`, `launch_toutv`, `tv_status`; `record_launch_check`; `remote_context`; `ecp_action` |
| `src/tvhub/api.py` | Routes | token middleware, remote-mode guards, 2 new endpoints |
| `src/tvhub/cli/common.py` | Wiring | pass `roku_mode` |
| `src/tvhub/cli/serve.py` | `tvhub serve` | pass `api_token` |
| `tests/test_remote_mode.py` | Tests | new |
| `tests/test_config.py` | Tests | new cases |
| `Dockerfile`, `.dockerignore`, `deploy/cloud.config.toml` | Container | new |
| `frontend/src/lib/Diary.svelte` | Diary sync card | "copied when the PC syncs" |
| `.github/workflows/deploy-backend.yml` | CI deploy | new |
| `frontend/src/lib/settings.ts` | Phone-local settings (localStorage) | new |
| `frontend/src/lib/api.ts` | HTTP layer | base URL, token, timeout, 401 hook, `server_unreachable`, new endpoints |
| `frontend/src/lib/Settings.svelte` | Settings screen | new |
| `frontend/src/lib/platform.ts` | Native/browser switch | new |
| `frontend/src/lib/roku.ts` | TS ECP client | new |
| `frontend/src/lib/roku.test.ts` | Tests | new |
| `frontend/src/lib/discovery.ts` | mDNS + subnet scan | new |
| `frontend/src/lib/discovery.test.ts` | Tests | new |
| `frontend/src/lib/launch.ts` | Post-launch + verify ports | new |
| `frontend/src/lib/launch.test.ts` | Tests | new |
| `frontend/src/lib/tv.ts` | TV façade used by components | new |
| `frontend/src/App.svelte`, `Remote.svelte`, `NowPlaying.svelte`, `TouTv.svelte` | UI | call `tv.*`; settings route |
| `frontend/capacitor.config.ts`, `frontend/android/**` | Capacitor shell | new (generated + edited) |
| `.github/workflows/android-release.yml` | APK release | new |

---

# M1 — Backend remote mode and token

### Task 1: Config fields

**Files:**
- Modify: `src/tvhub/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Config.roku_mode: Literal["direct", "remote"]` (default `"direct"`), `Config.api_token: str | None` (from env `TVHUB_API_TOKEN`, then `.env`; `repr=False`).

- [ ] **Step 1: Write the failing tests** (append to `tests/test_config.py`)

```python
def test_roku_mode_defaults_to_direct_and_no_token(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TVHUB_API_TOKEN", raising=False)
    path = tmp_path / "config.toml"
    path.write_text('tv_ip = "1.2.3.4"\n', encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.roku_mode == "direct"
    assert config.api_token is None


def test_remote_mode_and_token_from_env(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("TVHUB_API_TOKEN", "s3cret")
    path = tmp_path / "config.toml"
    path.write_text('roku_mode = "remote"\n', encoding="utf-8")
    config = load_config(path, env_file=tmp_path / ".env")
    assert config.roku_mode == "remote"
    assert config.api_token == "s3cret"
    assert "s3cret" not in repr(config)


def test_token_from_dotenv(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("TVHUB_API_TOKEN", raising=False)
    (tmp_path / ".env").write_text("TVHUB_API_TOKEN=fromfile\n", encoding="utf-8")
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    assert load_config(path, env_file=tmp_path / ".env").api_token == "fromfile"


def test_bad_roku_mode_rejected(tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('roku_mode = "cloud"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="roku_mode"):
        load_config(path, env_file=tmp_path / ".env")
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_config.py -k "roku_mode or token" -v` → `AttributeError: 'Config' object has no attribute 'roku_mode'`.

- [ ] **Step 3: Implement** in `config.py`:

```python
from typing import Literal

RokuMode = Literal["direct", "remote"]
```

Add to `Config` (after `turso`):

```python
    roku_mode: RokuMode = "direct"
    api_token: str | None = field(default=None, repr=False)
```

The token has to be read even when `config.toml` is absent, so restructure the start of `load_config`:

```python
def _api_token(env_file: Path) -> str | None:
    return os.environ.get("TVHUB_API_TOKEN") or read_dotenv(env_file).get("TVHUB_API_TOKEN") or None


def load_config(path: Path, env_file: Path = Path(".env")) -> Config:
    if not path.exists():
        return Config(api_token=_api_token(env_file))
    ...
    roku_mode = data.get("roku_mode", "direct")
    if roku_mode not in ("direct", "remote"):
        raise ValueError(f'{path}: roku_mode must be "direct" or "remote", not {roku_mode!r}.')
    return Config(
        ...,
        turso=turso,
        roku_mode=roku_mode,
        api_token=_api_token(env_file),
    )
```

- [ ] **Step 4: Run, expect PASS** — `uv run pytest tests/test_config.py -v`.
- [ ] **Step 5: Commit** — `feat(config): roku_mode and TVHUB_API_TOKEN`.

### Task 2: Hub remote mode

**Files:**
- Modify: `src/tvhub/errors.py`, `src/tvhub/core.py`, `src/tvhub/cli/common.py`
- Test: `tests/test_remote_mode.py` (new)

**Interfaces:**
- Consumes: `Config.roku_mode`.
- Produces:
  - `errors.RemoteModeDisabled(Exception)`
  - `Hub(..., roku_mode: RokuMode = "direct")`
  - `Hub.play(...) -> tuple[int, Plan]` (unchanged signature; in remote mode it does not touch the Roku)
  - `Hub.ecp_action(plan: Plan) -> dict` → `{"channel_id": str, "params": dict[str, str] | None, "post_launch": {"key": str, "settle_s": float, "attempts": int, "retry_s": float} | None}`
  - `Hub.launch_toutv(kind, slug) -> dict`; remote mode adds `"action": {"channel_id", "params", "post_launch": None}`
  - `Hub.record_launch_check(session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None) -> dict` (returns the session dict)
  - `Hub.remote_context() -> dict` → `{"subscribed_channels": list[str], "open_session": {"session_id", "title", "poster_url", "channel_id"} | None}`
  - `Hub.tv_status()` returns `"remote"` in remote mode.
  - `Hub.press`, `remote_apps`, `app_icon`, `launch_app` and `now_playing` raise `RemoteModeDisabled` in remote mode.

- [ ] **Step 1: Write the failing tests** — `tests/test_remote_mode.py`:

```python
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from test_api import runner, seed_slug
from tvhub.core import Hub
from tvhub.errors import RemoteModeDisabled
from tvhub.letterboxd import Letterboxd
from tvhub.roku import Roku


def make_hub(tmp_path: Path, fake: FakeRoku, mode: str) -> Hub:
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], sleep=lambda s: None, roku_mode=mode,
    )
    return hub


@pytest.fixture
def remote(tmp_path: Path):
    fake = FakeRoku()
    direct = make_hub(tmp_path, fake, "direct")
    direct.startup()  # resolves channel ids into the shared db, as the PC does
    seed_slug(direct)  # NOTLD with tmdb_id 10331; seed_slug(hub) later returns the same id
    fake.calls.clear()
    hub = make_hub(tmp_path, fake, "remote")
    hub.startup()
    return hub, fake


def test_startup_does_not_contact_roku(remote) -> None:
    _, fake = remote
    assert fake.calls == []


def test_play_returns_action_without_launching(remote) -> None:
    hub, fake = remote
    fid = seed_slug(hub)
    session_id, plan = hub.play(fid, "tubi", "deep_link")
    action = hub.ecp_action(plan)
    assert fake.calls == []
    assert action["channel_id"] == "41468"
    assert action["params"] == {"contentId": plan.content_id, "mediaType": plan.media_type or "movie"}
    assert action["post_launch"] is None
    assert hub.session(session_id)["launch_check"] == "pending"


def test_open_plan_has_no_params(remote) -> None:
    hub, _ = remote
    fid = seed_slug(hub)
    _, plan = hub.play(fid, "tubi", "open")
    assert hub.ecp_action(plan)["params"] is None


def test_record_launch_check(remote) -> None:
    hub, _ = remote
    fid = seed_slug(hub)
    session_id, plan = hub.play(fid, "tubi", "deep_link")
    session = hub.record_launch_check(session_id, True, 30, 5400, plan.link_source)
    assert session["launch_check"] == "ok"
    failed_id, _ = hub.play(fid, "tubi", "open")
    assert hub.record_launch_check(failed_id, False, None, None, None)["launch_check"] == "failed"


@pytest.mark.parametrize("call", [
    lambda h: h.press("Home"), lambda h: h.remote_apps(), lambda h: h.app_icon("13"),
    lambda h: h.launch_app("13"), lambda h: h.now_playing(),
])
def test_tv_endpoints_disabled(remote, call) -> None:
    hub, fake = remote
    with pytest.raises(RemoteModeDisabled):
        call(hub)
    assert fake.calls == []


def test_tv_status_is_remote(remote) -> None:
    hub, fake = remote
    assert hub.tv_status() == "remote"
    assert fake.calls == []


def test_remote_context(remote) -> None:
    hub, _ = remote
    fid = seed_slug(hub)
    session_id, _ = hub.play(fid, "tubi", "deep_link")
    ctx = hub.remote_context()
    assert ctx["subscribed_channels"] == ["41468"]
    assert ctx["open_session"]["session_id"] == session_id
    assert ctx["open_session"]["channel_id"] == "41468"


def test_direct_mode_still_launches(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, "direct")
    hub.startup()
    fid = seed_slug(hub)
    hub.play(fid, "tubi", "deep_link")
    assert any(path.startswith("/launch/41468") for _, path in fake.calls)
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_remote_mode.py -v` → `TypeError: Hub.__init__() got an unexpected keyword argument 'roku_mode'`.

- [ ] **Step 3: Implement.**

`errors.py`:

```python
class RemoteModeDisabled(Exception):
    """A TV-control endpoint was called while the backend runs with roku_mode = "remote"."""
```

`core.py` — the constructor takes `roku_mode: RokuMode = "direct"` (import `RokuMode` from `.config`) and stores it as `self.roku_mode`. Add:

```python
    @property
    def remote(self) -> bool:
        return self.roku_mode == "remote"

    def _require_direct(self) -> None:
        if self.remote:
            raise RemoteModeDisabled("the app controls the TV directly in remote mode")
```

`startup`: wrap the `resolve_channels` try block in `if not self.remote:`.

`play`: move the params dict into a helper and skip the launch in remote mode:

```python
    @staticmethod
    def _launch_params(plan: Plan) -> dict[str, str] | None:
        if plan.kind != "deep_link":
            return None
        return {"contentId": plan.content_id or "", "mediaType": plan.media_type or "movie"}

    def ecp_action(self, plan: Plan) -> dict:
        post = None
        if plan.post_launch_key:
            rule = rule_for(plan.service_id)
            post = {
                "key": plan.post_launch_key, "settle_s": rule.post_launch_settle_s,
                "attempts": rule.post_launch_attempts, "retry_s": rule.post_launch_retry_s,
            }
        return {"channel_id": plan.channel_id, "params": self._launch_params(plan), "post_launch": post}
```

In `play`, replace the `roku = self.roku()` … `roku.launch(...)` lines with:

```python
        if not self.remote:
            self.roku().launch(plan.channel_id, self._launch_params(plan))
```

`launch_toutv`: compute `params = {"contentId": title["slug"], "mediaType": media_type}`, then:

```python
        result = {"slug": title["slug"], "kind": title["kind"]}
        if self.remote:
            return {**result, "action": {"channel_id": channel_id, "params": params, "post_launch": None}}
        self.roku().launch(channel_id, params)
        return result
```

Refactor `verify_launch` so both paths share the bookkeeping:

```python
    def record_launch_check(
        self, session_id: int, ok: bool, position_s: int | None, duration_s: int | None, link_source: str | None
    ) -> dict:
        with self._db() as conn:
            session = library.get_session(conn, session_id)
            if session is None:
                raise NotFound(f"session {session_id}")
            library.set_launch_check(conn, session_id, "ok" if ok else "failed")
            if ok:
                library.update_session_progress(conn, session_id, position_s, duration_s)
                if session["plan"] == "deep_link" and link_source is not None:
                    library.mark_verified(conn, session["film_id"], session["service_id"], link_source, self.now())
        return self.session(session_id)
```

`verify_launch` keeps its Roku probing and then calls `self.record_launch_check(session_id, ok, media.position_s if media else None, media.duration_s if media else None, plan.link_source)`. Do not use `_open_session` here: it raises `Conflict` for sessions the user already closed, and today's `verify_launch` records the check regardless of status. `get_session` selects `s.*`, so `plan`, `film_id` and `service_id` are on the row.

```python
    def remote_context(self) -> dict:
        with self._db() as conn:
            subscribed = [s.channel_id for s in library.list_services(conn, subscribed_only=True) if s.channel_id]
            session = library.latest_open_session(conn)
            service = library.get_service(conn, session["service_id"]) if session else None
        open_session = None
        if session and service and service.channel_id:
            open_session = {
                "session_id": session["id"], "title": session["title"],
                "poster_url": session["poster_url"], "channel_id": service.channel_id,
            }
        return {"subscribed_channels": subscribed, "open_session": open_session}
```

Use `remote_context()` inside `remote_apps` and `now_playing` so the logic lives in one place (`rank` built from `subscribed_channels`; the film matches when `open_session["channel_id"] == app.id`).

Call `self._require_direct()` as the first line of `press`, `remote_apps`, `app_icon`, `launch_app` and `now_playing`. `tv_status`: `if self.remote: return "remote"` first.

`cli/common.py` `make_hub`: add `roku_mode=config.roku_mode`.

- [ ] **Step 4: Run, expect PASS** — `uv run pytest -v` (whole backend suite: the `verify_launch` refactor touches tests in `test_core.py` and `test_api.py`).
- [ ] **Step 5: Commit** — `feat(core): remote Roku mode`.

### Task 3: API — token, remote responses, new endpoints

**Files:**
- Modify: `src/tvhub/api.py`, `src/tvhub/cli/serve.py`
- Test: `tests/test_remote_mode.py` (append)

**Interfaces:**
- Consumes: Task 2 `Hub` API, `Config.api_token`.
- Produces:
  - `create_app(hub, static_dir=None, api_token: str | None = None)`
  - `POST /api/films/{id}/play` → remote: `{"session_id", "plan", "action"}`; direct: unchanged
  - `POST /api/sessions/{id}/launch-check` body `{ok: bool, position_s: int|null, duration_s: int|null, link_source: str|null}` → session dict
  - `GET /api/remote/context` → `Hub.remote_context()`
  - `RemoteModeDisabled` → `409 {"error": "remote_mode"}`
  - With a token configured: every `/api/*` request without `Authorization: Bearer <token>` → `401 {"error": "unauthorized"}`. Non-`/api` paths (static UI) are not checked.

- [ ] **Step 1: Write the failing tests** (append):

```python
from fastapi.testclient import TestClient

from tvhub.api import create_app


@pytest.fixture
def remote_client(remote):
    hub, fake = remote
    return TestClient(create_app(hub, api_token="tok")), fake


AUTH = {"Authorization": "Bearer tok"}


def test_token_required(remote_client) -> None:
    client, _ = remote_client
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"Authorization": "Bearer nope"}).status_code == 401
    r = client.get("/api/health", headers=AUTH)
    assert r.json() == {"tv": "remote"}


def test_no_token_configured_means_no_check(tmp_path: Path) -> None:
    hub = make_hub(tmp_path, FakeRoku(), "direct")
    hub.startup()
    assert TestClient(create_app(hub)).get("/api/health").status_code == 200


def test_play_response_has_action(remote_client) -> None:
    client, fake = remote_client
    fid = client.get("/api/films", params={"ref": "tmdb:10331"}, headers=AUTH).json()["film"]["id"]
    body = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"}, headers=AUTH).json()
    assert body["action"]["channel_id"] == "41468"
    assert not any(m == "POST" for m, _ in fake.calls)
    sid = body["session_id"]
    r = client.post(
        f"/api/sessions/{sid}/launch-check",
        json={"ok": True, "position_s": 1, "duration_s": 2, "link_source": body["plan"]["link_source"]},
        headers=AUTH,
    )
    assert r.json()["launch_check"] == "ok"


def test_disabled_endpoint_is_409(remote_client) -> None:
    client, _ = remote_client
    r = client.post("/api/remote/key/Home", headers=AUTH)
    assert (r.status_code, r.json()["error"]) == (409, "remote_mode")


def test_remote_context_endpoint(remote_client) -> None:
    client, _ = remote_client
    assert client.get("/api/remote/context", headers=AUTH).json()["subscribed_channels"] == ["41468"]
```

- [ ] **Step 2: Run, expect FAIL** — `uv run pytest tests/test_remote_mode.py -v` → `TypeError: create_app() got an unexpected keyword argument 'api_token'`.

- [ ] **Step 3: Implement** in `api.py`:

```python
import hmac
from .errors import DbUnreachable, RemoteModeDisabled

class LaunchCheckBody(BaseModel):
    ok: bool
    position_s: int | None = None
    duration_s: int | None = None
    link_source: str | None = None
```

Add `(RemoteModeDisabled, 409, "remote_mode")` to `_ERRORS`. In `create_app(hub, static_dir=None, api_token=None)`, right after the app is created:

```python
    if api_token:
        expected = f"Bearer {api_token}".encode()

        @app.middleware("http")
        async def require_token(request: Request, call_next):
            if request.url.path.startswith("/api/"):
                given = request.headers.get("authorization", "").encode()
                if not hmac.compare_digest(given, expected):
                    return JSONResponse({"error": "unauthorized", "detail": "missing or wrong token"}, status_code=401)
            return await call_next(request)
```

Change `play`:

```python
        session_id, plan = hub.play(film_id, body.service_id, body.kind)
        if hub.remote:
            return {"session_id": session_id, "plan": plan, "action": hub.ecp_action(plan)}
        background.add_task(hub.post_launch, plan)
        background.add_task(hub.verify_launch, session_id, plan)
        return {"session_id": session_id, "plan": plan}
```

New routes:

```python
    @app.post("/api/sessions/{session_id}/launch-check")
    def launch_check(session_id: int, body: LaunchCheckBody) -> dict:
        return hub.record_launch_check(session_id, body.ok, body.position_s, body.duration_s, body.link_source)

    @app.get("/api/remote/context")
    def remote_context() -> dict:
        return hub.remote_context()
```

Register `/api/remote/context` **before** `/api/remote/apps/{app_id}/icon` and the other `/api/remote/...` routes.

`serve.py`: `uvicorn.run(create_app(hub, UI_DIR, api_token=config.api_token), ...)`.

- [ ] **Step 4: Run, expect PASS** — `uv run pytest -v`.
- [ ] **Step 5: Commit** — `feat(api): bearer token, remote-mode actions, launch-check and remote context`.

### ✅ Checkpoint M1 (local, PC)

1. `cp config.toml /tmp/remote.toml`, set `roku_mode = "remote"` and `port = 8766` and delete the `[letterboxd]` section in the copy, then run `TVHUB_API_TOKEN=dev uv run tvhub --config /tmp/remote.toml serve` (`--config` is the top-level flag in `cli/__init__.py`).
2. `curl -s localhost:8766/api/health` → 401. `curl -s -H "Authorization: Bearer dev" localhost:8766/api/health` → `{"tv":"remote"}`.
3. `curl -s -H "Authorization: Bearer dev" "localhost:8766/api/films?ref=tmdb:10331"` → film JSON (proves Turso + TMDB work).
4. `curl -s -H "Authorization: Bearer dev" localhost:8766/api/letterboxd/status` → `"enabled": false`.
5. Confirm the **PC app is unaffected**: normal `uv run tvhub serve` still controls the TV.

---

# M2 — Backend on Cloud Run

### Task 4: Container

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `deploy/cloud.config.toml`

**Interfaces:**
- Produces: an image that runs `tvhub --config /app/deploy/cloud.config.toml serve`. It listens on port 8080 and expects these environment variables: `TURSO_AUTH_TOKEN`, `DEEPSEEK_API_KEY`, `TMDB_API_KEY`, `TVHUB_API_TOKEN`.

- [ ] **Step 1: `deploy/cloud.config.toml`.** Copy `services`, `country` and `[recommend]` from the user's `config.toml` **verbatim**: `Hub.startup` runs `sync_services` against the shared Turso database, so a different list would flip subscriptions every time either side starts. Add a comment in the file saying that. Do **not** copy `lbd` or `[letterboxd]`.

```toml
# Cloud Run backend. `services` MUST match the PC's config.toml: both sides run
# sync_services against the same Turso database at startup.
# No [letterboxd] section: Letterboxd sync runs on the PC only.
roku_mode = "remote"
host = "0.0.0.0"
port = 8080
db_path = "/tmp/tvhub.db"
services = ["crave", "shudder", "tubi", "appletv", "disney", "prime", "telequebec", "tv5", "nfb", "toutv", "midnightpulp", "pluto", "plex", "fawesome"]

[turso]
url = "libsql://tvhub-matthieugagne.aws-ca-central-1.turso.io"
```

- [ ] **Step 2: `Dockerfile`.**

```dockerfile
FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
COPY deploy ./deploy
RUN uv sync --frozen --no-dev
ENV PATH="/app/.venv/bin:$PATH"
CMD ["tvhub", "--config", "/app/deploy/cloud.config.toml", "serve"]
```

`.dockerignore`: `.venv`, `.worktrees`, `data`, `frontend`, `.env`, `config.toml`, `.pytest_cache`, `tests`, `docs`.

- [ ] **Step 3: Commit** — `build: Cloud Run container`. (It can't be built locally; Task 5 builds it.)

### Task 5: One-time GCP setup + first deploy (user + agent, Cloud Shell)

**Files:**
- Create: `deploy/README.md` (the exact commands below, so they can be re-run)

- [ ] **Step 1 (user, browser):** create a GCP project with billing enabled, and a **budget alert at $1**. Open Cloud Shell. Send the project ID only.
- [ ] **Step 2 (user, Cloud Shell)** — the agent writes these into `deploy/README.md` and the user pastes them:

```bash
PROJECT=<id>; REGION=northamerica-northeast1
gcloud config set project $PROJECT
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com secretmanager.googleapis.com iamcredentials.googleapis.com
# Each secret: paste the value at the prompt, then Ctrl-D. Never echo it.
gcloud secrets create turso-token --data-file=-
gcloud secrets create deepseek-key --data-file=-
gcloud secrets create tmdb-key --data-file=-
openssl rand -hex 32 | tee /dev/stderr | gcloud secrets create app-token --data-file=-   # note it for the phone
PN=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
for s in turso-token deepseek-key tmdb-key app-token; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$PN-compute@developer.gserviceaccount.com --role=roles/secretmanager.secretAccessor
done
```

- [ ] **Step 3 (user, Cloud Shell): first deploy from source**

```bash
git clone https://github.com/MatthieuGagne/tvhub && cd tvhub && git checkout <branch>
gcloud run deploy tvhub --source . --region $REGION --allow-unauthenticated \
  --min-instances 0 --cpu 1 --memory 512Mi --cpu-throttling \
  --set-secrets TURSO_AUTH_TOKEN=turso-token:latest,DEEPSEEK_API_KEY=deepseek-key:latest,TMDB_API_KEY=tmdb-key:latest,TVHUB_API_TOKEN=app-token:latest
```

`--allow-unauthenticated` is correct here: the app token, not IAM, guards `/api/*`.

- [ ] **Step 4: Verify free-tier limits** (spec §9). Read the current Cloud Run free tier page and record requests, vCPU-seconds and GiB-seconds per month in `deploy/README.md` with a link.
- [ ] **Step 5: Commit** `deploy/README.md` — `docs(deploy): Cloud Run one-time setup`.

### Task 6: Deploy workflow

**Files:**
- Create: `.github/workflows/deploy-backend.yml`

- [ ] **Step 1 (user, Cloud Shell): Workload Identity Federation for GitHub.** Add the commands to `deploy/README.md`:

```bash
gcloud iam service-accounts create gh-deploy
SA=gh-deploy@$PROJECT.iam.gserviceaccount.com
for r in run.admin cloudbuild.builds.editor artifactregistry.admin storage.admin iam.serviceAccountUser serviceusage.serviceUsageConsumer; do
  gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$SA --role=roles/$r
done
gcloud iam workload-identity-pools create github --location=global
gcloud iam workload-identity-pools providers create-oidc github --location=global --workload-identity-pool=github \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository \
  --attribute-condition="assertion.repository=='MatthieuGagne/tvhub'"
gcloud iam service-accounts add-iam-policy-binding $SA --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$PN/locations/global/workloadIdentityPools/github/attribute.repository/MatthieuGagne/tvhub"
```

Then set GitHub repository variables `GCP_PROJECT`, `GCP_WIF_PROVIDER` (`projects/$PN/locations/global/workloadIdentityPools/github/providers/github`) and `GCP_SA`.

- [ ] **Step 2: Workflow.**

```yaml
name: deploy-backend
on:
  push:
    branches: [master]
    paths: ["src/**", "pyproject.toml", "uv.lock", "Dockerfile", "deploy/**", ".github/workflows/deploy-backend.yml"]
  workflow_dispatch:
permissions: { contents: read, id-token: write }
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: astral-sh/setup-uv@v7
      - run: uv sync --frozen && uv run pytest
  deploy:
    needs: test
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: google-github-actions/auth@v3
        with:
          workload_identity_provider: ${{ vars.GCP_WIF_PROVIDER }}
          service_account: ${{ vars.GCP_SA }}
      - uses: google-github-actions/setup-gcloud@v3
      - run: >
          gcloud run deploy tvhub --source . --region northamerica-northeast1 --project ${{ vars.GCP_PROJECT }}
          --quiet --min-instances 0 --cpu 1 --memory 512Mi --cpu-throttling
          --set-secrets TURSO_AUTH_TOKEN=turso-token:latest,DEEPSEEK_API_KEY=deepseek-key:latest,TMDB_API_KEY=tmdb-key:latest,TVHUB_API_TOKEN=app-token:latest
```

Action majors follow the repo's Node 24 bump (`887cba9`, `9e93b4e`); check each has a floating major tag before committing.

- [ ] **Step 3: Commit** — `ci: deploy backend to Cloud Run`. After the PR merges, run it with `gh workflow run deploy-backend` and `gh run watch`.

### ✅ Checkpoint M2 (curl from the PC; token in `$T`, URL in `$U`)

1. `curl -s $U/api/health` → 401; with `-H "Authorization: Bearer $T"` → `{"tv":"remote"}`. Note the cold-start time.
2. `curl -s -H "Authorization: Bearer $T" "$U/api/films?ref=tmdb:10331"` → film JSON (TMDB key works from Cloud Run).
3. `curl -s -H "Authorization: Bearer $T" $U/api/diary` → the same entries the PC shows (shared Turso). `GET $U/api/letterboxd/status` → `"enabled": false`.
4. `curl -s -X POST -H "Authorization: Bearer $T" $U/api/recommendations/refresh`, then poll `GET /api/recommendations`. **Risk:** with `--cpu-throttling`, a refresh that runs after the response may stall. If it does not finish within 5 minutes, report it with the measured behaviour. The fallback is `--no-cpu-throttling`, which changes the billing model, so the user decides.

---

# M3 — Frontend: server URL, token, errors (PC browser)

### Task 7: Test tooling + settings store + API layer

**Files:**
- Modify: `frontend/package.json`, `frontend/vite.config.ts`, `frontend/src/lib/api.ts`
- Create: `frontend/src/lib/settings.ts`, `frontend/src/lib/api.test.ts`

**Interfaces:**
- Produces:
  - `settings.ts`: `type Settings = { baseUrl: string; token: string; tvIp: string | null; tvName: string | null }`, `loadSettings(): Settings`, `saveSettings(patch: Partial<Settings>): Settings`
  - `api.ts`:
    - `setUnauthorizedHandler(fn: () => void)`
    - `ApiError` codes `server_unreachable` (status 0) and `unauthorized` (401)
    - `api.launchCheck(id, body)`, `api.remoteContext()`
    - `api.play` returns `{ session_id: number; plan: Plan; action?: EcpAction }`
    - `api.toutvLaunch` returns `{ slug; kind; action?: EcpAction }`
    - `type EcpAction = { channel_id: string; params: Record<string, string> | null; post_launch: PostLaunch | null }`
    - `type PostLaunch = { key: string; settle_s: number; attempts: number; retry_s: number }`
    - `type RemoteContext = { subscribed_channels: string[]; open_session: { session_id: number; title: string; poster_url: string | null; channel_id: string } | null }`
    - `TvState` gains `'remote'`

- [ ] **Step 1: Tooling.** `cd frontend && npm i -D vitest happy-dom`. Add `"test": "vitest run"` to scripts. In `vite.config.ts` add `test: { environment: 'happy-dom' }` and put `/// <reference types="vitest/config" />` at the top.

- [ ] **Step 2: Write the failing tests** — `frontend/src/lib/api.test.ts`:

```ts
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, setUnauthorizedHandler } from './api';
import { saveSettings } from './settings';

beforeEach(() => localStorage.clear());
afterEach(() => vi.unstubAllGlobals());

describe('api layer', () => {
  it('prefixes base URL and sends bearer token', async () => {
    saveSettings({ baseUrl: 'https://x.run.app/', token: 'tok' });
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"tv":"remote"}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api.health();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://x.run.app/api/health');
    expect(new Headers(init.headers).get('authorization')).toBe('Bearer tok');
  });

  it('same-origin with no header when settings are empty', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api.health();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/health');
    expect(new Headers(fetchMock.mock.calls[0][1].headers).has('authorization')).toBe(false);
  });

  it('maps network failure to server_unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api.health()).rejects.toMatchObject({ code: 'server_unreachable', status: 0 });
  });

  it('calls the unauthorized handler on 401', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"error":"unauthorized"}', { status: 401 })));
    await expect(api.health()).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it('times out after 15 s', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})));
    const p = api.health();
    vi.advanceTimersByTime(15_000);
    await expect(p).rejects.toMatchObject({ code: 'server_unreachable' });
    vi.useRealTimers();
  });
});
```

- [ ] **Step 3: Run, expect FAIL** — `npm test` → `Failed to resolve import "./settings"`.

- [ ] **Step 4: Implement** `settings.ts`:

```ts
export type Settings = { baseUrl: string; token: string; tvIp: string | null; tvName: string | null };

const KEY = 'tvhub.settings';
const DEFAULTS: Settings = { baseUrl: '', token: '', tvIp: null, tvName: null };

export function loadSettings(): Settings {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') };
  } catch {
    return { ...DEFAULTS };
  }
}

export function saveSettings(patch: Partial<Settings>): Settings {
  const next = { ...loadSettings(), ...patch };
  next.baseUrl = next.baseUrl.trim().replace(/\/+$/, '');
  localStorage.setItem(KEY, JSON.stringify(next));
  return next;
}
```

`api.ts` — replace `call` and `upload` with one `request`:

```ts
import { loadSettings } from './settings';

const TIMEOUT_MS = 15_000;
let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) { onUnauthorized = fn; }

export function apiUrl(path: string): string {
  return loadSettings().baseUrl + path;
}

async function request<T>(method: 'GET' | 'POST', path: string, body?: BodyInit, contentType?: string): Promise<T> {
  const { token } = loadSettings();
  const headers: Record<string, string> = {};
  if (contentType) headers['content-type'] = contentType;
  if (token) headers['authorization'] = `Bearer ${token}`;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new ApiError(0, 'server_unreachable', 'timed out')), TIMEOUT_MS);
  });
  let res: Response;
  try {
    res = await Promise.race([fetch(apiUrl(path), { method, headers, body }), timeout]);
  } catch (e) {
    if (e instanceof ApiError) throw e;
    throw new ApiError(0, 'server_unreachable', String(e));
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 401) onUnauthorized();
  return parse<T>(res);
}

const call = <T>(method: 'GET' | 'POST', path: string, body?: unknown) =>
  request<T>(method, path, body === undefined ? undefined : JSON.stringify(body), body === undefined ? undefined : 'application/json');

async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  return request<T>('POST', path, form);
}
```

Add the types listed under Interfaces, update the `play`/`toutvLaunch` return types, and add the new endpoints:

```ts
  launchCheck: (id: number, body: { ok: boolean; position_s: number | null; duration_s: number | null; link_source: string | null }) =>
    call<Session>('POST', `/api/sessions/${id}/launch-check`, body),
  remoteContext: () => call<RemoteContext>('GET', '/api/remote/context'),
```

`appIconUrl` keeps returning a URL, built with `apiUrl(...)`. Add to `MESSAGES`: `server_unreachable: 'Server unreachable.'`, `unauthorized: 'Wrong or missing app token. Check Settings.'`, `remote_mode: 'The server cannot reach the TV; use the app on home Wi‑Fi.'`.

- [ ] **Step 5: Run, expect PASS** — `npm test && npm run check`.
- [ ] **Step 6: Commit** — `feat(frontend): configurable server URL, token, timeout and error mapping`.

### Task 8: Settings screen

**Files:**
- Create: `frontend/src/lib/Settings.svelte`
- Modify: `frontend/src/App.svelte`

**Interfaces:**
- Consumes: `loadSettings`, `saveSettings`, `setUnauthorizedHandler`.
- Produces: an App view key `'settings'`. `Settings.svelte` props: `{ onSaved: () => void }`. M6 adds the TV section to this file.

- [ ] **Step 1: Read `App.svelte`** to learn how views and tabs are switched (the same mechanism Remote/Diary/TouTv use) and add a `settings` view the same way, with a gear button in the header.
- [ ] **Step 2: `Settings.svelte`** — a form with "Server URL" (`type="url"`, placeholder `https://tvhub-….run.app`), "App token" (`type="password"`), and Save. Save calls `saveSettings({ baseUrl, token })`, then `api.health()`. It shows "Connected" or `describe(e)`, and calls `onSaved()` on success. Use the existing `card` and `muted` classes from `app.css`.
- [ ] **Step 3: Wire 401.** In `App.svelte` `onMount`: `setUnauthorizedHandler(() => { view = 'settings'; })`. Also open `settings` on start when running natively with an empty `baseUrl` (`isNative()` from Task 10 does not exist yet, so for now check `loadSettings().baseUrl === '' && location.protocol === 'https:' && location.hostname === 'localhost'`; Task 11 replaces this with `isNative()`).
- [ ] **Step 4: `TvState 'remote'`.** In the header TV indicator, show nothing for `remote` (Task 13 replaces it with the phone's own probe).
- [ ] **Step 5: Diary sync card.** In `Diary.svelte`, replace "copied every Monday" with "copied when the PC syncs" (spec §4.4; the weekly Action was removed in `13c2207`). The "Sync now" button already hides when `status.enabled` is false.
- [ ] **Step 6: Run** `npm run check && npm test`. **Commit** — `feat(frontend): settings screen and 401 redirect`.

### ✅ Checkpoint M3 (PC browser)

1. Start the M1 remote-mode backend on `:8766` with `TVHUB_API_TOKEN=dev`. In `vite.config.ts`, temporarily point the proxy at `:8766` (revert afterwards; do not commit), then `npm run dev`.
2. Open `localhost:5173`. Any call → 401 → the settings screen opens. Enter token `dev` (URL empty = same origin) → "Connected"; Diary, Playlists and Recommended load. Diary shows no "Sync now" button.
3. Stop the backend → actions show "Server unreachable." (not "Failed to fetch").
4. Normal PC mode (`tvhub serve`, no token) still works with empty settings.

---

# M4 — TypeScript Roku client and discovery (pure logic)

### Task 9: Roku client

**Files:**
- Create: `frontend/src/lib/roku.ts`, `frontend/src/lib/roku.test.ts`

**Interfaces:**
- Produces:

```ts
export type HttpResponse = { status: number; text: string };
export type Http = {
  get(url: string, timeoutMs: number): Promise<HttpResponse>;
  post(url: string, timeoutMs: number): Promise<HttpResponse>;
  getDataUrl(url: string, timeoutMs: number): Promise<string>;
};
export class RokuUnreachable extends Error {}
export class RokuControlDisabled extends Error {}
export type RokuApp = { id: string; name: string };
export type MediaState = { state: string; position_s: number | null; duration_s: number | null };
export class RokuClient {
  constructor(ip: string, http: Http);
  keypress(key: string): Promise<void>;
  launch(channelId: string, params?: Record<string, string> | null): Promise<void>;
  apps(): Promise<RokuApp[]>;
  activeApp(): Promise<RokuApp | null>;
  mediaPlayer(): Promise<MediaState>;
  deviceInfo(): Promise<Record<string, string>>;
  iconDataUrl(appId: string): Promise<string>;
}
export const ECP_PORT = 8060;
```

- [ ] **Step 1: Write the failing tests** — `roku.test.ts`. The XML matches what `tests/fake_roku.py` serves, which mirrors the real TV:

```ts
import { describe, expect, it } from 'vitest';
import { RokuClient, RokuControlDisabled, RokuUnreachable, type Http } from './roku';

function fakeHttp(routes: Record<string, string | number>, log: string[] = []): Http {
  const answer = async (method: string, url: string) => {
    log.push(`${method} ${url}`);
    const path = new URL(url).pathname + new URL(url).search;
    const r = routes[path] ?? routes[new URL(url).pathname];
    if (r === undefined) throw new Error('network');
    return typeof r === 'number' ? { status: r, text: '' } : { status: 200, text: r };
  };
  return {
    get: (u) => answer('GET', u),
    post: (u) => answer('POST', u),
    getDataUrl: async (u) => `data:image/png;base64,${btoa(u)}`,
  };
}

describe('RokuClient', () => {
  it('parses apps', async () => {
    const roku = new RokuClient('1.2.3.4', fakeHttp({
      '/query/apps': '<apps><app id="41468" type="appl">Tubi - Free Movies &amp; TV</app><app id="13">Prime Video</app></apps>',
    }));
    expect(await roku.apps()).toEqual([{ id: '41468', name: 'Tubi - Free Movies & TV' }, { id: '13', name: 'Prime Video' }]);
  });

  it('home screen active app is null', async () => {
    const roku = new RokuClient('h', fakeHttp({ '/query/active-app': '<active-app><app>Roku</app></active-app>' }));
    expect(await roku.activeApp()).toBeNull();
  });

  it('parses media player ms to s', async () => {
    const roku = new RokuClient('h', fakeHttp({
      '/query/media-player': '<player error="false" state="play"><position>61500 ms</position><duration>5400000 ms</duration></player>',
    }));
    expect(await roku.mediaPlayer()).toEqual({ state: 'play', position_s: 61, duration_s: 5400 });
  });

  it('launch encodes params and uses port 8060', async () => {
    const log: string[] = [];
    const roku = new RokuClient('1.2.3.4', fakeHttp({ '/launch/41468': '' }, log));
    await roku.launch('41468', { contentId: 'a b', mediaType: 'movie' });
    expect(log).toEqual(['POST http://1.2.3.4:8060/launch/41468?contentId=a+b&mediaType=movie']);
  });

  it('keypress encodes Lit_ keys', async () => {
    const log: string[] = [];
    await new RokuClient('h', fakeHttp({ '/keypress/Lit_%23': '' }, log)).keypress('Lit_#');
    expect(log[0]).toBe('POST http://h:8060/keypress/Lit_%23');
  });

  it('403 is control disabled, network error is unreachable', async () => {
    await expect(new RokuClient('h', fakeHttp({ '/keypress/Home': 403 })).keypress('Home')).rejects.toBeInstanceOf(RokuControlDisabled);
    await expect(new RokuClient('h', fakeHttp({})).keypress('Home')).rejects.toBeInstanceOf(RokuUnreachable);
  });

  it('device info to record', async () => {
    const roku = new RokuClient('h', fakeHttp({ '/query/device-info': '<device-info><user-device-name>Salon</user-device-name><model-name>Sharp Roku TV</model-name></device-info>' }));
    expect(await roku.deviceInfo()).toMatchObject({ 'user-device-name': 'Salon', 'model-name': 'Sharp Roku TV' });
  });
});
```

- [ ] **Step 2: Run, expect FAIL** — `npm test -- roku` → cannot resolve `./roku`.

- [ ] **Step 3: Implement** `roku.ts`:

```ts
export const ECP_PORT = 8060;
const TIMEOUT_MS = 2000;
const LAUNCH_TIMEOUT_MS = 10_000; // cold-start launch of Prime took >2 s (Checkpoint 7a)

export type HttpResponse = { status: number; text: string };
export type Http = {
  get(url: string, timeoutMs: number): Promise<HttpResponse>;
  post(url: string, timeoutMs: number): Promise<HttpResponse>;
  getDataUrl(url: string, timeoutMs: number): Promise<string>;
};
export class RokuError extends Error {}
export class RokuUnreachable extends RokuError {}
export class RokuControlDisabled extends RokuError {}
export type RokuApp = { id: string; name: string };
export type MediaState = { state: string; position_s: number | null; duration_s: number | null };

const msToS = (t: string | null | undefined) => (t ? Math.floor(parseInt(t, 10) / 1000) : null);

export class RokuClient {
  private base: string;
  constructor(public readonly ip: string, private http: Http) {
    this.base = `http://${ip}:${ECP_PORT}`;
  }

  private async send(method: 'GET' | 'POST', path: string, timeoutMs = TIMEOUT_MS): Promise<string> {
    let res: HttpResponse;
    try {
      res = await (method === 'GET' ? this.http.get : this.http.post).call(this.http, this.base + path, timeoutMs);
    } catch (e) {
      throw new RokuUnreachable(`${method} ${path}: ${e}`);
    }
    if (res.status === 403) throw new RokuControlDisabled('TV refused control: enable Settings > System > Advanced system settings > Control by mobile apps');
    if (res.status >= 400) throw new RokuError(`${method} ${path} -> HTTP ${res.status}`);
    return res.text;
  }

  private async xml(path: string): Promise<Element> {
    const doc = new DOMParser().parseFromString(await this.send('GET', path), 'application/xml');
    if (doc.querySelector('parsererror')) throw new RokuError(`GET ${path}: invalid XML`);
    return doc.documentElement;
  }

  keypress(key: string) { return this.send('POST', `/keypress/${encodeURIComponent(key)}`).then(() => {}); }

  launch(channelId: string, params?: Record<string, string> | null) {
    const q = params ? `?${new URLSearchParams(params)}` : '';
    return this.send('POST', `/launch/${channelId}${q}`, LAUNCH_TIMEOUT_MS).then(() => {});
  }

  async apps(): Promise<RokuApp[]> {
    return [...(await this.xml('/query/apps')).getElementsByTagName('app')].map((a) => ({
      id: a.getAttribute('id') ?? '', name: (a.textContent ?? '').trim(),
    }));
  }

  async activeApp(): Promise<RokuApp | null> {
    const app = (await this.xml('/query/active-app')).getElementsByTagName('app')[0];
    const id = app?.getAttribute('id');
    return id ? { id, name: (app.textContent ?? '').trim() } : null;
  }

  async mediaPlayer(): Promise<MediaState> {
    const root = await this.xml('/query/media-player');
    const text = (tag: string) => root.getElementsByTagName(tag)[0]?.textContent;
    return { state: root.getAttribute('state') ?? 'none', position_s: msToS(text('position')), duration_s: msToS(text('duration')) };
  }

  async deviceInfo(): Promise<Record<string, string>> {
    return Object.fromEntries([...(await this.xml('/query/device-info')).children].map((c) => [c.tagName, c.textContent ?? '']));
  }

  iconDataUrl(appId: string): Promise<string> {
    return this.http.getDataUrl(`${this.base}/query/icon/${encodeURIComponent(appId)}`, TIMEOUT_MS);
  }
}
```

- [ ] **Step 4: Run, expect PASS** — `npm test -- roku`.
- [ ] **Step 5: Commit** — `feat(frontend): TypeScript Roku ECP client`.

### Task 10: Discovery and launch sequence

**Files:**
- Create: `frontend/src/lib/discovery.ts`, `discovery.test.ts`, `launch.ts`, `launch.test.ts`

**Interfaces:**
- Consumes: `RokuClient`, `Http`, `MediaState` (Task 9); `EcpAction`, `PostLaunch` (Task 7).
- Produces:

```ts
// discovery.ts
export type MdnsService = { addresses: string[]; txt: Record<string, string> };
export type Mdns = { browse(onService: (s: MdnsService) => void): () => void }; // returns stop()
export type FoundTv = { ip: string; name: string };
export function rokuCandidates(s: MdnsService): string[];               // [] unless txt.integrator === 'Roku'; IPv4 only
export function scanSubnets(known: string[]): string[];                  // ordered, unique /24 prefixes "a.b.c"
export async function confirm(ip: string, http: Http): Promise<FoundTv | null>;
export async function discover(opts: { http: Http; mdns: Mdns; cachedIp: string | null; mdnsWaitMs?: number; concurrency?: number }): Promise<FoundTv[]>;

// launch.ts
export type Sleep = (ms: number) => Promise<void>;
export async function waitForChannel(roku: RokuClient, channelId: string, sleep: Sleep): Promise<boolean>;
export async function pressPostLaunchKey(roku: RokuClient, p: PostLaunch, sleep: Sleep): Promise<void>;
export async function runAction(roku: RokuClient, a: EcpAction, sleep: Sleep): Promise<void>;          // launch + post-launch
export async function verify(roku: RokuClient, channelId: string, sleep: Sleep): Promise<{ ok: boolean; position_s: number | null; duration_s: number | null }>;
```

- [ ] **Step 1: Write the failing tests.** `discovery.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import { discover, rokuCandidates, scanSubnets, type Mdns } from './discovery';
import type { Http } from './roku';

const INFO = (name: string) => `<device-info><user-device-name>${name}</user-device-name></device-info>`;

function http(tvs: Record<string, string>): Http & { hits: string[] } {
  const hits: string[] = [];
  const get = async (url: string) => {
    hits.push(url);
    const ip = new URL(url).hostname;
    if (!(ip in tvs)) throw new Error('timeout');
    return { status: 200, text: INFO(tvs[ip]) };
  };
  return { hits, get, post: get, getDataUrl: async () => '' };
}

const mdnsOf = (...svcs: { addresses: string[]; txt: Record<string, string> }[]): Mdns => ({
  browse(cb) { svcs.forEach(cb); return () => {}; },
});

describe('discovery', () => {
  it('keeps only Roku-integrated AirPlay services, IPv4', () => {
    expect(rokuCandidates({ addresses: ['192.168.1.66', 'fe80::1'], txt: { integrator: 'Roku' } })).toEqual(['192.168.1.66']);
    expect(rokuCandidates({ addresses: ['192.168.1.9'], txt: { manufacturer: 'Apple' } })).toEqual([]);
  });

  it('orders subnets: known first, then defaults, unique', () => {
    expect(scanSubnets(['192.168.1.66', '10.0.0.5'])).toEqual(['192.168.1', '10.0.0', '192.168.0']);
  });

  it('mDNS hit confirmed by device-info', async () => {
    const h = http({ '192.168.1.66': 'Salon' });
    const found = await discover({ http: h, mdns: mdnsOf({ addresses: ['192.168.1.66'], txt: { integrator: 'Roku' } }), cachedIp: null, mdnsWaitMs: 10 });
    expect(found).toEqual([{ ip: '192.168.1.66', name: 'Salon' }]);
  });

  it('mDNS service that is not a Roku on 8060 is dropped, then scan finds it', async () => {
    const h = http({ '192.168.1.70': 'Chambre' });
    const found = await discover({ http: h, mdns: mdnsOf({ addresses: ['192.168.1.66'], txt: { integrator: 'Roku' } }), cachedIp: null, mdnsWaitMs: 10, concurrency: 64 });
    expect(found).toEqual([{ ip: '192.168.1.70', name: 'Chambre' }]);
    expect(h.hits.every((u) => u.includes(':8060/query/device-info'))).toBe(true);
  });

  it('scan starts with cached subnet and returns several TVs', async () => {
    const h = http({ '10.0.0.4': 'A', '10.0.0.200': 'B' });
    const found = await discover({ http: h, mdns: mdnsOf(), cachedIp: '10.0.0.9', mdnsWaitMs: 10, concurrency: 64 });
    expect(found.map((t) => t.name).sort()).toEqual(['A', 'B']);
    expect(new URL(h.hits[0]).hostname.startsWith('10.0.0.')).toBe(true);
  });
});
```

`launch.test.ts` mirrors the Python tests for `wait_for_channel`/`press_post_launch_key` in `tests/test_core.py` (read them and port the scenarios). At minimum:

```ts
import { describe, expect, it } from 'vitest';
import { pressPostLaunchKey, runAction, verify, waitForChannel } from './launch';
import type { RokuClient } from './roku';

function fakeRoku(script: { active: (string | null)[]; states: string[] }) {
  const keys: string[] = [];
  const launches: string[] = [];
  let a = 0, s = 0;
  const roku = {
    activeApp: async () => { const id = script.active[Math.min(a++, script.active.length - 1)]; return id ? { id, name: id } : null; },
    mediaPlayer: async () => ({ state: script.states[Math.min(s++, script.states.length - 1)], position_s: 10, duration_s: 100 }),
    keypress: async (k: string) => { keys.push(k); },
    launch: async (c: string) => { launches.push(c); },
  } as unknown as RokuClient;
  return { roku, keys, launches };
}
const noSleep = async () => {};

describe('launch sequence', () => {
  it('waits until the channel is active', async () => {
    const { roku } = fakeRoku({ active: [null, null, '13'], states: ['close'] });
    expect(await waitForChannel(roku, '13', noSleep)).toBe(true);
  });
  it('gives up after 15 s of polls', async () => {
    const { roku } = fakeRoku({ active: [null], states: ['close'] });
    expect(await waitForChannel(roku, '13', noSleep)).toBe(false);
  });
  it('presses the key until the player leaves close', async () => {
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['close', 'close', 'play'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 }, noSleep);
    expect(keys).toEqual(['Select', 'Select']);
  });
  it('does not press when already playing', async () => {
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['play'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 }, noSleep);
    expect(keys).toEqual([]);
  });
  it('runAction launches then runs the post-launch key', async () => {
    const { roku, keys, launches } = fakeRoku({ active: ['13'], states: ['close', 'play'] });
    await runAction(roku, { channel_id: '13', params: null, post_launch: { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 } }, noSleep);
    expect([launches, keys]).toEqual([['13'], ['Select']]);
  });
  it('verify ok only when channel active and playing', async () => {
    expect((await verify(fakeRoku({ active: ['13'], states: ['play'] }).roku, '13', noSleep)).ok).toBe(true);
    expect((await verify(fakeRoku({ active: ['12'], states: ['play'] }).roku, '13', noSleep)).ok).toBe(false);
  });
});
```

- [ ] **Step 2: Run, expect FAIL** — `npm test`.

- [ ] **Step 3: Implement** `launch.ts`. This ports `core.py`, with the constants copied from there:

```ts
import type { EcpAction, PostLaunch } from './api';
import { RokuError, type RokuClient } from './roku';

export type Sleep = (ms: number) => Promise<void>;
export const VERIFY_DELAY_MS = 8000;
const POLL_MS = 500;
const CHANNEL_TIMEOUT_MS = 15_000;
const PLAYER_POLL_MS = 1000;
const PLAYING = new Set(['play', 'pause', 'buffer']);

export async function waitForChannel(roku: RokuClient, channelId: string, sleep: Sleep): Promise<boolean> {
  const polls = Math.round(CHANNEL_TIMEOUT_MS / POLL_MS);
  for (let i = 0; i <= polls; i++) {
    const active = await roku.activeApp().catch(() => null);
    if (active?.id === channelId) return true;
    if (i < polls) await sleep(POLL_MS);
  }
  return false;
}

export async function pressPostLaunchKey(roku: RokuClient, p: PostLaunch, sleep: Sleep): Promise<void> {
  const state = async () => (await roku.mediaPlayer().catch(() => null))?.state;
  if ((await state()) !== undefined && (await state()) !== 'close') return;
  const polls = p.retry_s > 0 ? Math.max(1, Math.ceil((p.retry_s * 1000) / PLAYER_POLL_MS)) : 1;
  for (let a = 0; a < p.attempts; a++) {
    await roku.keypress(p.key);
    for (let i = 0; i < polls; i++) {
      if (p.retry_s > 0) await sleep(PLAYER_POLL_MS);
      const s = await state();
      if (s !== undefined && s !== 'close') return;
    }
  }
}

export async function runAction(roku: RokuClient, a: EcpAction, sleep: Sleep): Promise<void> {
  await roku.launch(a.channel_id, a.params);
  if (!a.post_launch) return;
  try {
    if (!(await waitForChannel(roku, a.channel_id, sleep))) return;
    if (a.post_launch.settle_s) await sleep(a.post_launch.settle_s * 1000);
    await pressPostLaunchKey(roku, a.post_launch, sleep);
  } catch (e) {
    if (!(e instanceof RokuError)) throw e;
    console.warn('post-launch key failed', e);
  }
}

export async function verify(roku: RokuClient, channelId: string, sleep: Sleep) {
  await sleep(VERIFY_DELAY_MS);
  try {
    const [active, media] = [await roku.activeApp(), await roku.mediaPlayer()];
    const ok = active?.id === channelId && PLAYING.has(media.state);
    return { ok, position_s: ok ? media.position_s : null, duration_s: ok ? media.duration_s : null };
  } catch {
    return { ok: false, position_s: null, duration_s: null };
  }
}
```

Fix the double `state()` call in `pressPostLaunchKey` so it is queried once (matching Python: on a query error it falls through to pressing). Keep the tests' call-count expectations.

`discovery.ts`:

```ts
import { ECP_PORT, type Http } from './roku';

export type MdnsService = { addresses: string[]; txt: Record<string, string> };
export type Mdns = { browse(onService: (s: MdnsService) => void): () => void };
export type FoundTv = { ip: string; name: string };

const IPV4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const DEFAULT_SUBNETS = ['192.168.1', '192.168.0', '10.0.0'];
const PROBE_TIMEOUT_MS = 700;

export function rokuCandidates(s: MdnsService): string[] {
  return s.txt.integrator === 'Roku' ? s.addresses.filter((a) => IPV4.test(a)) : [];
}

export function scanSubnets(known: string[]): string[] {
  const prefixes = known.filter((ip) => IPV4.test(ip)).map((ip) => ip.split('.').slice(0, 3).join('.'));
  return [...new Set([...prefixes, ...DEFAULT_SUBNETS])];
}

export async function confirm(ip: string, http: Http): Promise<FoundTv | null> {
  try {
    const res = await http.get(`http://${ip}:${ECP_PORT}/query/device-info`, PROBE_TIMEOUT_MS);
    if (res.status !== 200 || !res.text.includes('<device-info')) return null;
    const doc = new DOMParser().parseFromString(res.text, 'application/xml');
    const pick = (t: string) => doc.getElementsByTagName(t)[0]?.textContent?.trim();
    return { ip, name: pick('user-device-name') || pick('friendly-device-name') || pick('model-name') || ip };
  } catch {
    return null;
  }
}

async function pool<T>(items: T[], size: number, fn: (t: T) => Promise<void>) {
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(size, items.length) }, async () => {
    while (i < items.length) await fn(items[i++]);
  }));
}

export async function discover(o: { http: Http; mdns: Mdns; cachedIp: string | null; mdnsWaitMs?: number; concurrency?: number }): Promise<FoundTv[]> {
  const seen: string[] = [];
  const stop = o.mdns.browse((s) => seen.push(...rokuCandidates(s)));
  await new Promise((r) => setTimeout(r, o.mdnsWaitMs ?? 3000));
  stop();
  const found = new Map<string, FoundTv>();
  for (const tv of await Promise.all([...new Set(seen)].map((ip) => confirm(ip, o.http)))) if (tv) found.set(tv.ip, tv);
  if (found.size) return [...found.values()];
  for (const subnet of scanSubnets([o.cachedIp ?? '', ...seen])) {
    const ips = Array.from({ length: 254 }, (_, n) => `${subnet}.${n + 1}`);
    await pool(ips, o.concurrency ?? 64, async (ip) => { const tv = await confirm(ip, o.http); if (tv) found.set(ip, tv); });
    if (found.size) break;
  }
  return [...found.values()];
}
```

The `scanSubnets` test expects `['192.168.1', '10.0.0', '192.168.0']`: known prefixes come first, then defaults not already present. The implementation above produces that order.

- [ ] **Step 4: Run, expect PASS** — `npm test && npm run check`.
- [ ] **Step 5: Commit** — `feat(frontend): Roku discovery and post-launch sequence`.

### ✅ Checkpoint M4

`npm test` green: all of `api`, `roku`, `discovery`, `launch`. No device needed. Report the test count.

---

# M5 — Capacitor shell, data only

### Task 11: Capacitor project + native HTTP + platform switch

**Files:**
- Create: `frontend/capacitor.config.ts`, `frontend/android/**` (generated), `frontend/src/lib/platform.ts`, `frontend/src/lib/nativeHttp.ts`
- Modify: `frontend/package.json`, `frontend/android/app/build.gradle`, `frontend/android/app/src/main/AndroidManifest.xml`, `frontend/.gitignore` if present, `App.svelte` (replace the Task 8 heuristic with `isNative()`)

**Interfaces:**
- Produces: `platform.ts` → `isNative(): boolean` (wraps `Capacitor.isNativePlatform()`); `nativeHttp.ts` → `nativeHttp: Http` (Task 9 type) built on `CapacitorHttp`.

- [ ] **Step 1: Install.** In `frontend/`: `npm i @capacitor/core@^9 @mhaberler/capacitor-zeroconf-nsd@5.1.1 && npm i -D @capacitor/cli@^9 @capacitor/android@^9`. Then `npx cap init tvhub ca.matthieugagne.tvhub --web-dir dist`.

- [ ] **Step 2: `capacitor.config.ts`.**

```ts
import type { CapacitorConfig } from '@capacitor/cli';

const config: CapacitorConfig = {
  appId: 'ca.matthieugagne.tvhub',
  appName: 'tvhub',
  webDir: 'dist',
  android: { allowMixedContent: true },
  server: { androidScheme: 'https', cleartext: true },
  plugins: { CapacitorHttp: { enabled: true } },
};
export default config;
```

- [ ] **Step 3: Add the platform.** `npm run build && npx cap add android`. Edit `android/app/build.gradle` `defaultConfig` and add the line `targetSdkVersion 36` (spec §2: without it the target defaults to compileSdk 37). In `AndroidManifest.xml` `<application>`, add `android:usesCleartextTraffic="true"`. Confirm that **no** `ACCESS_LOCAL_NETWORK` permission is present (`grep -r ACCESS_LOCAL_NETWORK android/` must be empty, including merged plugin manifests after a build: `android/app/build/intermediates/merged_manifests`).

- [ ] **Step 4: Zeroconf build patch, if needed.** Run `cd android && ./gradlew assembleDebug`. If it fails on `proguard-android.txt`, run `npm i -D patch-package`, add `"postinstall": "patch-package"`, change `proguard-android.txt` → `proguard-android-optimize.txt` in `node_modules/@mhaberler/capacitor-zeroconf-nsd/android/build.gradle`, then `npx patch-package @mhaberler/capacitor-zeroconf-nsd`. Commit the `patches/` file.

- [ ] **Step 5: `platform.ts` and `nativeHttp.ts`.**

```ts
// platform.ts
import { Capacitor } from '@capacitor/core';
export const isNative = (): boolean => Capacitor.isNativePlatform();
```

```ts
// nativeHttp.ts
import { CapacitorHttp } from '@capacitor/core';
import type { Http } from './roku';

const opts = (url: string, ms: number) => ({ url, connectTimeout: ms, readTimeout: ms, responseType: 'text' as const });

export const nativeHttp: Http = {
  async get(url, ms) { const r = await CapacitorHttp.get(opts(url, ms)); return { status: r.status, text: String(r.data ?? '') }; },
  async post(url, ms) { const r = await CapacitorHttp.post({ ...opts(url, ms), data: '' }); return { status: r.status, text: String(r.data ?? '') }; },
  async getDataUrl(url, ms) {
    const r = await CapacitorHttp.get({ url, connectTimeout: ms, readTimeout: ms, responseType: 'blob' });
    if (r.status >= 400) throw new Error(`HTTP ${r.status}`);
    return `data:${r.headers['Content-Type'] ?? r.headers['content-type'] ?? 'image/png'};base64,${r.data}`;
  },
};
```

Read `node_modules/@capacitor/core/types/core-plugins.d.ts` and confirm the option names (`connectTimeout`, `readTimeout`, `responseType`) and that a `blob` response arrives as base64 in `data`. Adjust to match.

- [ ] **Step 6: `.gitignore`.** Commit `android/` except `android/app/build`, `android/build`, `android/.gradle`, `android/local.properties`, `android/app/src/main/assets/public` (the generated ignores usually cover this; check `git status`).

- [ ] **Step 7: Run** `npm run check && npm test`. **Commit** — `feat(android): Capacitor 9 shell, target SDK 36, native HTTP`.

### ✅ Checkpoint M5 (Pixel 9, USB)

1. `npm run build && npx cap sync android && cd android && ./gradlew assembleDebug`.
2. `~/tools/platform-tools/adb.exe install -r app/build/outputs/apk/debug/app-debug.apk`.
3. Launch: the settings screen opens. Enter the Cloud Run URL and the app token (the user types the token on the phone; it never goes through chat) → "Connected".
4. Search a film, open Diary and Recommended: the data matches the PC.
5. Turn on airplane mode → "Server unreachable." Enter a wrong token → the settings screen opens.
6. TV features show the `remote_mode` message at this point. That is expected until M6.

---

# M6 — Phone drives the TV

### Task 12: TV façade + mDNS adapter

**Files:**
- Create: `frontend/src/lib/tv.ts`, `frontend/src/lib/mdns.ts`

**Interfaces:**
- Consumes: `isNative`, `nativeHttp`, `RokuClient`, `discover`, `runAction`, `verify`, `api`, `loadSettings`/`saveSettings`.
- Produces: `tv.ts`:

```ts
export type TvStatus = 'connected' | 'unreachable' | 'control_disabled' | 'not_set';
export const tv: {
  status(): Promise<TvStatus>;
  press(key: string): Promise<void>;
  apps(): Promise<RemoteApp[]>;                        // subscribed first, as the backend does
  iconUrl(appId: string): Promise<string>;              // backend URL in the browser, data URL natively
  launchApp(appId: string): Promise<void>;
  nowPlaying(): Promise<NowPlaying>;
  play(filmId: number, plan: Plan, onSession: (s: Session) => void): Promise<void>;
  toutvLaunch(kind: TouTvKind, slug: string): Promise<void>;
  find(): Promise<FoundTv[]>;                            // native only
  choose(found: FoundTv): void;
};
```

`mdns.ts` → `zeroconfMdns: Mdns`, built on `@mhaberler/capacitor-zeroconf-nsd`.

- [ ] **Step 1: `mdns.ts`.** Read `node_modules/@mhaberler/capacitor-zeroconf-nsd/dist/esm/definitions.d.ts` first. Per spec §2, results arrive **only through the `watch()` callback**, not the `discover` event. Write:

```ts
import { ZeroConf } from '@mhaberler/capacitor-zeroconf-nsd';
import type { Mdns } from './discovery';

export const zeroconfMdns: Mdns = {
  browse(onService) {
    let id: string | undefined;
    ZeroConf.watch({ type: '_airplay._tcp.', domain: 'local.' }, (r) => {
      if (r?.action === 'resolved' && r.service) {
        onService({ addresses: r.service.ipv4Addresses ?? [], txt: r.service.txtRecord ?? {} });
      }
    }).then((cb) => { id = cb; });
    return () => { ZeroConf.unwatch({ type: '_airplay._tcp.', domain: 'local.' }).catch(() => {}); void id; };
  },
};
```

Adjust the field names to the `.d.ts` (`ipv4Addresses`, `txtRecord`, the `unwatch` signature). These are the only assumptions.

- [ ] **Step 2: `tv.ts`.** Browser branch: delegate to the existing `api.*` calls (`api.press`, `api.remoteApps`, `api.appIconUrl`, `api.launchApp`, `api.nowPlaying`, `api.toutvLaunch`). `play` calls `api.play`, then polls `api.session` until `launch_check !== 'pending'` (the loop moved out of `App.svelte`). `status` maps `api.health().tv`.

Native branch:

```ts
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

function roku(): RokuClient {
  const { tvIp } = loadSettings();
  if (!tvIp) throw new RokuUnreachable('no TV chosen');
  return new RokuClient(tvIp, nativeHttp);
}

/** One automatic re-discovery and one retry when the cached IP stops answering (spec §6). */
async function withTv<T>(fn: (r: RokuClient) => Promise<T>): Promise<T> {
  try {
    return await fn(roku());
  } catch (e) {
    if (!(e instanceof RokuUnreachable)) throw e;
    const found = await discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: loadSettings().tvIp });
    const same = found.find((t) => t.name === loadSettings().tvName) ?? (found.length === 1 ? found[0] : undefined);
    if (!same) throw e;
    saveSettings({ tvIp: same.ip, tvName: same.name });
    return fn(roku());
  }
}
```

- `press`: `withTv((r) => r.keypress(key))`. Reuse the backend's key allow-list by porting `REMOTE_KEYS`/`is_remote_key` from `roku.py` into `roku.ts` (`isRemoteKey`), and reject other keys.
- `apps`: `const [apps, ctx] = await Promise.all([withTv((r) => r.apps()), api.remoteContext()])`, then rank by `ctx.subscribed_channels` exactly like `Hub.remote_apps`.
- `iconUrl`: memoised `withTv((r) => r.iconDataUrl(id))`.
- `nowPlaying`: active app + media player + `api.remoteContext().open_session` matched on `channel_id`, returned in the `NowPlaying` shape.
- `play`:

```ts
const res = await api.play(filmId, plan);           // session is recorded server-side first
onSession(await api.session(res.session_id));
if (!res.action) return;                            // direct-mode backend already launched
let check = { ok: false, position_s: null as number | null, duration_s: null as number | null };
try {
  await withTv((r) => runAction(r, res.action!, sleep));
  check = await verify(roku(), res.action.channel_id, sleep);
} finally {
  onSession(await api.launchCheck(res.session_id, { ...check, link_source: res.plan.link_source ?? null }));
}
```

  A `RokuUnreachable` from `runAction` propagates after the session has been recorded and marked `failed`, so the UI shows `tv_unreachable` (spec §6).
- `toutvLaunch`: `const r = await api.toutvLaunch(kind, slug); if (r.action) await withTv((c) => runAction(c, r.action!, sleep));`
- `status`: `withTv((r) => r.deviceInfo())`, mapping to `'connected' | 'unreachable' | 'control_disabled'`, or `'not_set'` when there is no `tvIp`.
- `find`: `discover(...)`. `choose`: `saveSettings({ tvIp, tvName })`.

Make `describe()` in `api.ts` understand `RokuUnreachable` → `MESSAGES.tv_unreachable` and `RokuControlDisabled` → `MESSAGES.tv_control_disabled`.

- [ ] **Step 3: Run** `npm run check && npm test`. **Commit** — `feat(frontend): TV façade switching between backend and direct ECP`.

### Task 13: UI wiring

**Files:**
- Modify: `App.svelte`, `Remote.svelte`, `NowPlaying.svelte`, `TouTv.svelte`, `Settings.svelte`

- [ ] **Step 1:** Replace every TV call with `tv.*`:
  - `Remote.svelte`: `api.press` → `tv.press`, `api.remoteApps` → `tv.apps`, `api.launchApp` → `tv.launchApp`. `<img src={api.appIconUrl(id)}>` becomes an `{#await tv.iconUrl(app.id) then src}<img {src} …>{/await}`.
  - `NowPlaying.svelte`: `api.nowPlaying` → `tv.nowPlaying`; the icon goes through `tv.iconUrl` the same way.
  - `TouTv.svelte`: `api.toutvLaunch` → `tv.toutvLaunch`.
  - `App.svelte`: `play()` becomes `await tv.play(filmId, plan, (s) => (current = s))` and loses its polling loop. The header TV indicator uses `tv.status()` natively and `api.health()` in the browser.
- [ ] **Step 2: TV unreachable state** (spec §6). When `tv.status()` is not `connected`, disable the Remote keys, the Now Playing poll and the Tou.tv launch buttons, and show `MESSAGES.tv_unreachable`. Play stays enabled (the session is recorded even if the launch fails).
- [ ] **Step 3: Settings TV section** (native only): the current TV name and IP; a **Find TV** button that runs `tv.find()` with a spinner, choosing automatically when there is exactly one result or listing several by name (radio buttons) when there are more; and a **Manual IP** field whose Save runs `confirm(ip, nativeHttp)` and stores the TV only if it answers. On first launch with no `tvIp`, run Find TV automatically after the server settings are saved.
- [ ] **Step 4: Run** `npm run check && npm test`. **Commit** — `feat(frontend): phone-side TV control and Find TV`.

### ✅ Checkpoint M6 (Pixel 9 on home Wi‑Fi, Sharp Roku at 192.168.1.66)

Build and install as in M5, then:
1. Settings › Find TV → "Sharp Roku TV" (or its user name) appears within about 3 s (mDNS path; check `adb logcat | grep -i zeroconf` if not).
2. On the TV, turn off AirPlay → Find TV still finds it through the subnet scan. Turn AirPlay back on.
3. Remote: Home, Up/Down and Select work; the app grid shows icons, subscribed services first.
4. Play a Tubi film → it launches on the TV, and the session shows `launch_check` = `ok` after about 8 s. Play a Prime film → the profile picker is dismissed by Select.
5. Now Playing shows the film title while playing.
6. Tou.tv: launching a title opens it on the TV.
7. Set a wrong manual IP (e.g. `.99`) → the next keypress re-discovers and works (stale-IP path).
8. Mobile data only (Wi‑Fi off) → Play records the session and shows "TV not reachable"; Remote, Now Playing and Tou.tv launch are disabled.
9. PC: `tvhub serve` and the browser UI still control the TV exactly as before.

---

# M7 — Release pipeline

### Task 14: Signed APK on GitHub Releases

**Files:**
- Create: `.github/workflows/android-release.yml`
- Modify: `frontend/android/app/build.gradle` (release signing from env)

- [ ] **Step 1 (user, PC):** create the signing key once, outside the repo:

```bash
"$JAVA_HOME/bin/keytool" -genkeypair -v -keystore ~/tvhub-release.jks -alias tvhub -keyalg RSA -keysize 2048 -validity 10000
base64 -w0 ~/tvhub-release.jks > /tmp/ks.b64
gh secret set ANDROID_KEYSTORE_B64 < /tmp/ks.b64 && rm /tmp/ks.b64
gh secret set ANDROID_KEYSTORE_PASSWORD     # typed at the prompt
gh secret set ANDROID_KEY_PASSWORD
```

Back up `~/tvhub-release.jks`: losing it means later releases cannot install over the app.

- [ ] **Step 2: `build.gradle`** signing:

```groovy
android {
    signingConfigs {
        release {
            storeFile System.getenv("ANDROID_KEYSTORE") ? file(System.getenv("ANDROID_KEYSTORE")) : null
            storePassword System.getenv("ANDROID_KEYSTORE_PASSWORD")
            keyAlias "tvhub"
            keyPassword System.getenv("ANDROID_KEY_PASSWORD")
        }
    }
    buildTypes { release { signingConfig signingConfigs.release } }
}
```

Set `versionCode` from `System.getenv("VERSION_CODE")?.toInteger() ?: 1` so every release installs as an update.

- [ ] **Step 3: Workflow.**

```yaml
name: android-release
on:
  push:
    tags: ["android-v*"]
  workflow_dispatch:
permissions: { contents: write }
jobs:
  apk:
    runs-on: ubuntu-latest
    defaults: { run: { working-directory: frontend } }
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-node@v7
        with: { node-version: 24, cache: npm, cache-dependency-path: frontend/package-lock.json }
      - uses: actions/setup-java@v6
        with: { distribution: microsoft, java-version: 21 }
      - run: npm ci && npm run check && npm test && npm run build && npx cap sync android
      - run: echo "$ANDROID_KEYSTORE_B64" | base64 -d > $RUNNER_TEMP/release.jks
        env: { ANDROID_KEYSTORE_B64: "${{ secrets.ANDROID_KEYSTORE_B64 }}" }
      - working-directory: frontend/android
        run: ./gradlew assembleRelease
        env:
          ANDROID_KEYSTORE: ${{ runner.temp }}/release.jks
          ANDROID_KEYSTORE_PASSWORD: ${{ secrets.ANDROID_KEYSTORE_PASSWORD }}
          ANDROID_KEY_PASSWORD: ${{ secrets.ANDROID_KEY_PASSWORD }}
          VERSION_CODE: ${{ github.run_number }}
      - run: mv android/app/build/outputs/apk/release/app-release.apk tvhub.apk
      - uses: softprops/action-gh-release@v2
        with: { files: frontend/tvhub.apk, tag_name: "${{ github.ref_name }}" }
```

- [ ] **Step 4: Commit** — `ci: signed Android release APK`.

### ✅ Checkpoint M7 — spec §8 acceptance (on device, required before done)

1. Tag `android-v0.1.0` and push; `gh run watch` → the release has `tvhub.apk`.
2. On the Pixel 9: uninstall the **debug** build (its signature differs), download the APK from the Release page in Chrome, and install it.
3. Run through M6 checkpoint items 1, 3, 4 and 8 on the release build.
4. Tag `android-v0.1.1` → the new APK **installs as an update** over 0.1.0, and the settings (server URL, token, TV) are kept.
5. Push a backend change to `master` → `deploy-backend` deploys, and the phone keeps working.
6. Log a film on the phone → the diary shows it waiting; start the PC app → it reaches Letterboxd.

---

## Spec coverage

| Spec § | Task |
|---|---|
| 3 Architecture | M1–M6 |
| 4.1 Remote Roku mode | 2, 3 |
| 4.2 Authentication | 1, 3 |
| 4.3 Packaging | 4 |
| 4.4 Letterboxd and TMDB | 4, 5, 8 step 5; M1 item 4, M7 item 6 |
| 5.1 Shell (target 36, no ACCESS_LOCAL_NETWORK, cleartext, CapacitorHttp) | 11 |
| 5.2 Frontend (base URL, token, settings, native vs browser) | 7, 8, 12, 13 |
| 5.3 TS Roku client | 9 |
| 5.4 Discovery (mDNS, subnet scan, pick, cache, re-discover, patch-package) | 10, 11, 12, 13 |
| 6 Error handling | 7 (timeout, unreachable, 401), 12–13 (TV unreachable, stale IP) |
| 7 Deployment / distribution | 5, 6, 14 |
| 8 Testing | tests in 1–3, 7, 9, 10; device checks M5–M7 |
| 9 Risks (free-tier check, AirPlay dependency) | 5 step 4, M6 item 2 |
