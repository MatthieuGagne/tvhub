# M1 Play-to-Log Slice Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From a phone browser, look up a Letterboxd film, start it on the Sharp Roku TV through a subscribed streaming service, and log it to Letterboxd and the local diary — built integration-first, one service at a time (Tubi, then Prime Video, then Crave).

**Architecture:** Python package `tvhub` (FastAPI + SQLite) at the repo root, with focused modules: `roku` (ECP client), `letterboxd` (`lbd` subprocess wrapper), `resolver` (pure service rules and play-plan ordering), `library` (SQLite queries), `core` (orchestration, `Hub`), `api` (thin routes), `cli/` (one module per command group). A Svelte 5 + Vite PWA in `frontend/` is built to `frontend/dist` and served by FastAPI.

**Tech Stack:** Python 3.13, uv, FastAPI, uvicorn, httpx, pytest; Node 24, Svelte 5 (runes), Vite, TypeScript, svelte-check.

**Spec:** `docs/superpowers/specs/2026-12-16-tvhub-design.md`

## Global Constraints

- Platform: Windows 11. Run Python through `uv run` from the repo root; run PowerShell only as `pwsh`.
- Python `>=3.13`. Runtime dependencies: `fastapi`, `uvicorn[standard]`, `httpx` only. Dev: `pytest` only. No ORM; `sqlite3` stdlib.
- Letterboxd is reached **only** by running the `lbd` CLI as a subprocess. Never import `lbd`'s Python modules. Never read, store, or log the Letterboxd cookie.
- Streaming availability comes **only** from the JustWatch GraphQL API (`https://apis.justwatch.com/graphql`, no key, timeout 10 s, country from config, default `CA`). `lbd watch` is not used: it returns 5 random services per call (Checkpoint 2).
- Roku ECP: `http://{tv_ip}:8060`, request timeout **2 s**; POSTs send an empty body.
- After a launch with a post-launch key: wait **2 s**, then press the key. Launch verification runs **8 s** after launch.
- Server listens on `0.0.0.0:8765` by default. Config file `config.toml` (git-ignored) at the repo root, path overridable with env `TVHUB_CONFIG`.
- `lbd` subprocess timeout **60 s**, with env `PYTHONIOENCODING=utf-8`.
- API errors are JSON `{"error": "<code>", "detail": "<message>"}` with codes: `tv_unreachable` (503), `tv_control_disabled` (503), `letterboxd_unavailable` (503), `letterboxd_error` (502), `justwatch_error` (502), `not_found` (404), `conflict` (409), `bad_request` (400).
- No silent swallowing: any caught external failure is either returned to the caller or logged with `logging.warning`.
- Unit tests never touch the network, the real TV, or the real `lbd`. Real integrations are exercised only at **checkpoints**.
- CLI commands that write to Letterboxd default to `--dry-run`; posting requires an explicit `--post`.

## How this plan is organized

Each **iteration** adds one integration or one layer and ends with a **checkpoint**: the controller and the user run the new code against the real TV and/or real `lbd`. **An iteration's checkpoint must pass before the next iteration starts**; a failed checkpoint is fixed inside its iteration. Checkpoint results (IDs, keys, outcomes) are recorded in the SDD ledger and, for TV facts, in the spec's §4 "Facts established" table.

| Iteration | Integration / layer | Checkpoint proves |
|---|---|---|
| 1 | Roku ECP | tvhub can see the TV, press keys, and deep-link a Tubi movie |
| 2 | Letterboxd (`lbd`) + JustWatch | tvhub reads film data (with TMDB id), gets complete stream offers from JustWatch, and logs (dry-run) |
| 3 | Letterboxd → Tubi | `tvhub play <letterboxd url>` starts the film on the TV |
| 4 | SQLite + Hub | play creates a session, verification works, log posts from a session |
| 5 | HTTP API | the API answers from the phone over the LAN |
| 6 | PWA | full phone flow: find → play → log |
| 7 | Prime Video | Prime deep link works end to end, plans ordered across services |
| 8 | Crave | Crave channel discovered and deep link works end to end |

Out of M1 (spec stays authoritative): playlists and import, title search (`lbd` live search currently fails with "Provide a Letterboxd film slug or URL"), search-fallback plans, manual link paste, progress polling and 90 % preselect, Continue watching, diary sync from Letterboxd, full remote and now-playing, settings screen, Netflix/YouTube/Apple TV rules.

Addition to the spec's data model: `play_session.launch_check` (`pending`/`ok`/`failed`) stores the verification result so the UI can show "Didn't start?".

## File structure (end of M1)

```text
pyproject.toml              uv project, package tvhub (src layout)
config.example.toml         documented config template
src/tvhub/__init__.py
src/tvhub/__main__.py       python -m tvhub → cli.main
src/tvhub/config.py         Config + load_config
src/tvhub/roku.py           ECP client + SSDP discovery
src/tvhub/models.py         shared frozen dataclasses
src/tvhub/letterboxd.py     lbd runner + Letterboxd wrapper
src/tvhub/justwatch.py      JustWatch GraphQL client (title match + offers)
src/tvhub/resolver.py       service rules, link extraction, plan ordering (pure)
src/tvhub/db.py             schema + connect()
src/tvhub/library.py        SQLite queries
src/tvhub/core.py           Hub orchestration
src/tvhub/api.py            FastAPI app factory
src/tvhub/cli/__init__.py   main(): argparse root, registers command modules
src/tvhub/cli/common.py     factories + expected CLI errors
src/tvhub/cli/probe.py      tvhub probe discover|info|launch|keys|watch
src/tvhub/cli/lb.py         tvhub lb film|log
src/tvhub/cli/jw.py         tvhub jw offers
src/tvhub/cli/play.py       tvhub play|prompt|log
src/tvhub/cli/serve.py      tvhub serve
tests/fake_roku.py          in-process fake ECP (httpx.MockTransport)
tests/fixtures/lbd_film_notld.json   recorded `lbd film` output
tests/stub_justwatch.py     JustWatch stand-in for Hub/API tests
tests/test_*.py
frontend/…                  Svelte PWA
```

---

## Iteration 1 — Roku ECP integration

### Task 1.1: Project scaffold and config

**Files:**
- Create: `pyproject.toml`, `.gitignore` (append), `config.example.toml`, `src/tvhub/__init__.py`, `src/tvhub/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces: `Config` (fields `tv_ip: str | None = None`, `host: str = "0.0.0.0"`, `port: int = 8765`, `db_path: Path = Path("data/tvhub.db")`, `services: tuple[str, ...] = DEFAULT_SERVICES`, `lbd: str = "lbd"`); `DEFAULT_SERVICES = ("tubi",)`; `load_config(path: Path) -> Config`.

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "tvhub"
version = "0.1.0"
description = "Personal TV viewing hub: playlists, Letterboxd, Roku control"
requires-python = ">=3.13"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.32",
    "httpx>=0.28",
]

[project.scripts]
tvhub = "tvhub.cli:main"

[dependency-groups]
dev = ["pytest>=8"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/tvhub"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["tests"]
```

- [ ] **Step 2: Append to `.gitignore`** (create if absent; keep existing lines)

```gitignore
.venv/
__pycache__/
*.pyc
.pytest_cache/
data/
config.toml
frontend/node_modules/
frontend/dist/
```

- [ ] **Step 3: Create `config.example.toml`**

```toml
# Copy to config.toml (git-ignored) and edit.
# TV IP: on the TV, Settings > Network > About. Or run: uv run tvhub probe discover
tv_ip = "192.168.1.100"
host = "0.0.0.0"
port = 8765
db_path = "data/tvhub.db"
# Services you subscribe to, highest priority first. Known: tubi
services = ["tubi"]
# lbd executable name or full path
lbd = "lbd"
```

- [ ] **Step 4: Write failing test `tests/test_config.py`**

```python
from pathlib import Path

from tvhub.config import DEFAULT_SERVICES, Config, load_config


def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nope.toml")
    assert cfg == Config()
    assert cfg.port == 8765
    assert cfg.services == DEFAULT_SERVICES


def test_values_are_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        'tv_ip = "10.0.0.5"\nport = 9000\ndb_path = "x/y.db"\nservices = ["tubi"]\nlbd = "C:/bin/lbd.exe"\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.tv_ip == "10.0.0.5"
    assert cfg.port == 9000
    assert cfg.db_path == Path("x/y.db")
    assert cfg.services == ("tubi",)
    assert cfg.lbd == "C:/bin/lbd.exe"
    assert cfg.host == "0.0.0.0"
```

- [ ] **Step 5: Run test to verify it fails**

Run: `uv sync` then `uv run pytest tests/test_config.py -v`
Expected: FAIL with `ModuleNotFoundError` for `tvhub` or `tvhub.config`.

- [ ] **Step 6: Implement `src/tvhub/__init__.py` and `src/tvhub/config.py`**

```python
# src/tvhub/__init__.py
"""tvhub: personal TV viewing hub."""
```

```python
# src/tvhub/config.py
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_SERVICES: tuple[str, ...] = ("tubi",)


@dataclass(frozen=True)
class Config:
    tv_ip: str | None = None
    host: str = "0.0.0.0"
    port: int = 8765
    db_path: Path = Path("data/tvhub.db")
    services: tuple[str, ...] = DEFAULT_SERVICES
    lbd: str = "lbd"


def load_config(path: Path) -> Config:
    if not path.exists():
        return Config()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    defaults = Config()
    return Config(
        tv_ip=data.get("tv_ip", defaults.tv_ip),
        host=data.get("host", defaults.host),
        port=int(data.get("port", defaults.port)),
        db_path=Path(data.get("db_path", defaults.db_path)),
        services=tuple(data.get("services", defaults.services)),
        lbd=data.get("lbd", defaults.lbd),
    )
```

- [ ] **Step 7: Run test to verify it passes**

Run: `uv run pytest tests/test_config.py -v`
Expected: 2 passed.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml uv.lock .gitignore config.example.toml src/tvhub/__init__.py src/tvhub/config.py tests/test_config.py
git commit -m "feat: scaffold tvhub package with config"
```

---

### Task 1.2: Roku ECP client and fake

**Files:**
- Create: `src/tvhub/roku.py`, `tests/fake_roku.py`
- Test: `tests/test_roku.py`

**Interfaces:**
- Produces: `Roku(ip: str, transport: httpx.BaseTransport | None = None)` with `keypress(key: str) -> None`, `launch(channel_id: str, params: dict[str, str] | None = None) -> None`, `apps() -> list[App]`, `active_app() -> App | None`, `media_player() -> MediaState`, `device_info() -> dict[str, str]`; dataclasses `App(id: str, name: str)`, `MediaState(state: str, position_s: int | None, duration_s: int | None)`; errors `RokuError`, `RokuUnreachable(RokuError)`, `RokuControlDisabled(RokuError)`; `parse_ssdp_location(response: str) -> str | None`; `discover(timeout: float = 3.0) -> str | None`; constants `ECP_PORT = 8060`, `ECP_TIMEOUT_S = 2.0`. Test helper `tests/fake_roku.FakeRoku` with attributes `calls: list[tuple[str, str]]`, `apps: list[tuple[str, str]]`, `active: tuple[str, str] | None`, `state: str`, `position_ms: int | None`, `duration_ms: int | None`, `forbid_control: bool`, `down: bool`, and property `transport`.

- [ ] **Step 1: Create the fake `tests/fake_roku.py`**

```python
"""In-process fake of the Roku ECP HTTP API, for httpx.MockTransport."""

from urllib.parse import unquote

import httpx


class FakeRoku:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []  # (method, path with query)
        self.apps: list[tuple[str, str]] = [
            ("41468", "Tubi - Free Movies & TV"),
            ("13", "Prime Video"),
            ("99999", "Crave"),
        ]
        self.active: tuple[str, str] | None = None  # (id, name); None = home screen
        self.state = "close"
        self.position_ms: int | None = None
        self.duration_ms: int | None = None
        self.forbid_control = False  # keypress/launch return 403
        self.down = False  # every request raises ConnectError

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("unreachable", request=request)
        path = unquote(request.url.raw_path.decode())
        self.calls.append((request.method, path))
        route = request.url.path
        if request.method == "POST":
            if self.forbid_control:
                return httpx.Response(403)
            if route.startswith("/launch/"):
                app_id = route.removeprefix("/launch/")
                name = dict(self.apps).get(app_id, "Unknown")
                self.active = (app_id, name)
            return httpx.Response(200)
        if route == "/query/apps":
            body = "".join(f'<app id="{i}" type="appl" version="1.0">{n}</app>' for i, n in self.apps)
            return httpx.Response(200, text=f"<apps>{body}</apps>")
        if route == "/query/active-app":
            inner = "<app>Roku</app>" if self.active is None else f'<app id="{self.active[0]}">{self.active[1]}</app>'
            return httpx.Response(200, text=f"<active-app>{inner}</active-app>")
        if route == "/query/media-player":
            parts = [f'<player error="false" state="{self.state}">']
            if self.position_ms is not None:
                parts.append(f"<position>{self.position_ms} ms</position>")
            if self.duration_ms is not None:
                parts.append(f"<duration>{self.duration_ms} ms</duration>")
            parts.append("</player>")
            return httpx.Response(200, text="".join(parts))
        if route == "/query/device-info":
            return httpx.Response(
                200,
                text="<device-info><model-name>Sharp Roku TV</model-name>"
                "<software-version>14.1.4</software-version></device-info>",
            )
        return httpx.Response(404)
```

- [ ] **Step 2: Write failing tests `tests/test_roku.py`**

```python
import pytest

from fake_roku import FakeRoku
from tvhub.roku import (
    App,
    MediaState,
    Roku,
    RokuControlDisabled,
    RokuUnreachable,
    parse_ssdp_location,
)


@pytest.fixture
def fake() -> FakeRoku:
    return FakeRoku()


@pytest.fixture
def roku(fake: FakeRoku) -> Roku:
    return Roku("10.0.0.5", transport=fake.transport)


def test_keypress_posts(roku: Roku, fake: FakeRoku) -> None:
    roku.keypress("Select")
    assert fake.calls == [("POST", "/keypress/Select")]


def test_launch_with_params(roku: Roku, fake: FakeRoku) -> None:
    roku.launch("41468", {"contentId": "675222", "mediaType": "movie"})
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]


def test_launch_without_params(roku: Roku, fake: FakeRoku) -> None:
    roku.launch("13")
    assert fake.calls == [("POST", "/launch/13")]


def test_apps(roku: Roku) -> None:
    assert App("13", "Prime Video") in roku.apps()


def test_active_app_home_is_none(roku: Roku) -> None:
    assert roku.active_app() is None


def test_active_app_after_launch(roku: Roku) -> None:
    roku.launch("13")
    assert roku.active_app() == App("13", "Prime Video")


def test_media_player_parses_ms_to_seconds(roku: Roku, fake: FakeRoku) -> None:
    fake.state, fake.position_ms, fake.duration_ms = "play", 61_500, 5_400_000
    assert roku.media_player() == MediaState("play", 61, 5400)


def test_media_player_without_position(roku: Roku) -> None:
    assert roku.media_player() == MediaState("close", None, None)


def test_device_info(roku: Roku) -> None:
    assert roku.device_info()["model-name"] == "Sharp Roku TV"


def test_403_is_control_disabled(roku: Roku, fake: FakeRoku) -> None:
    fake.forbid_control = True
    with pytest.raises(RokuControlDisabled):
        roku.keypress("Home")


def test_connect_error_is_unreachable(roku: Roku, fake: FakeRoku) -> None:
    fake.down = True
    with pytest.raises(RokuUnreachable):
        roku.device_info()


def test_parse_ssdp_location() -> None:
    resp = "HTTP/1.1 200 OK\r\nCache-Control: max-age=3600\r\nST: roku:ecp\r\nLOCATION: http://192.168.1.42:8060/\r\n\r\n"
    assert parse_ssdp_location(resp) == "192.168.1.42"
    assert parse_ssdp_location("HTTP/1.1 200 OK\r\n\r\n") is None
```

- [ ] **Step 3: Run tests to verify they fail**

Run: `uv run pytest tests/test_roku.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tvhub.roku'`.

- [ ] **Step 4: Implement `src/tvhub/roku.py`**

```python
"""Roku External Control Protocol (ECP) client."""

import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

import httpx

ECP_PORT = 8060
ECP_TIMEOUT_S = 2.0
SSDP_ADDR = ("239.255.255.250", 1900)
SSDP_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\n"
    "Host: 239.255.255.250:1900\r\n"
    'Man: "ssdp:discover"\r\n'
    "ST: roku:ecp\r\n\r\n"
)


class RokuError(Exception):
    pass


class RokuUnreachable(RokuError):
    pass


class RokuControlDisabled(RokuError):
    pass


@dataclass(frozen=True)
class App:
    id: str
    name: str


@dataclass(frozen=True)
class MediaState:
    state: str  # e.g. "play", "pause", "buffer", "close", "stop"
    position_s: int | None
    duration_s: int | None


def _ms_to_s(text: str | None) -> int | None:
    if not text:
        return None
    return int(text.split()[0]) // 1000


class Roku:
    def __init__(self, ip: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            base_url=f"http://{ip}:{ECP_PORT}", timeout=ECP_TIMEOUT_S, transport=transport
        )

    def _request(self, method: str, path: str) -> httpx.Response:
        try:
            resp = self._client.request(method, path, content=b"" if method == "POST" else None)
        except httpx.TransportError as e:
            raise RokuUnreachable(f"{method} {path}: {e}") from e
        if resp.status_code == 403:
            raise RokuControlDisabled(
                "TV refused control: enable Settings > System > Advanced system settings > Control by mobile apps"
            )
        if resp.status_code >= 400:
            raise RokuError(f"{method} {path} -> HTTP {resp.status_code}")
        return resp

    def _xml(self, path: str) -> ET.Element:
        resp = self._request("GET", path)
        try:
            return ET.fromstring(resp.text)
        except ET.ParseError as e:
            raise RokuError(f"GET {path}: invalid XML: {e}") from e

    def keypress(self, key: str) -> None:
        self._request("POST", f"/keypress/{key}")

    def launch(self, channel_id: str, params: dict[str, str] | None = None) -> None:
        path = f"/launch/{channel_id}"
        if params:
            path += "?" + urlencode(params)
        self._request("POST", path)

    def apps(self) -> list[App]:
        return [App(a.get("id", ""), (a.text or "").strip()) for a in self._xml("/query/apps").iter("app")]

    def active_app(self) -> App | None:
        app = self._xml("/query/active-app").find("app")
        if app is None or app.get("id") is None:
            return None
        return App(app.get("id", ""), (app.text or "").strip())

    def media_player(self) -> MediaState:
        root = self._xml("/query/media-player")
        return MediaState(
            state=root.get("state", "none"),
            position_s=_ms_to_s(root.findtext("position")),
            duration_s=_ms_to_s(root.findtext("duration")),
        )

    def device_info(self) -> dict[str, str]:
        return {child.tag: (child.text or "") for child in self._xml("/query/device-info")}


def parse_ssdp_location(response: str) -> str | None:
    for line in response.splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "location":
            return urlsplit(value.strip()).hostname
    return None


def discover(timeout: float = 3.0) -> str | None:
    """Return the IP of the first Roku answering an SSDP search, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.settimeout(timeout)
        sock.sendto(SSDP_REQUEST.encode(), SSDP_ADDR)
        try:
            data, _ = sock.recvfrom(4096)
        except TimeoutError:
            return None
    return parse_ssdp_location(data.decode(errors="replace"))
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_roku.py -v`
Expected: 12 passed.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/roku.py tests/fake_roku.py tests/test_roku.py
git commit -m "feat: add Roku ECP client with in-process fake"
```

---

### Task 1.3: CLI skeleton and `tvhub probe`

**Files:**
- Create: `src/tvhub/__main__.py`, `src/tvhub/cli/__init__.py`, `src/tvhub/cli/common.py`, `src/tvhub/cli/probe.py`

**Interfaces:**
- Consumes: `Config`, `load_config`; `Roku`, `RokuError`, `RokuUnreachable`, `discover`.
- Produces: `tvhub.cli.main(argv: list[str] | None = None) -> None`; `tvhub.cli.COMMANDS` (tuple of modules, each exposing `register(sub: argparse._SubParsersAction) -> None` whose parsers call `set_defaults(func=<callable(config: Config, args: Namespace) -> None>)`); `cli.common.make_roku(config: Config) -> Roku`; `cli.common.EXPECTED_ERRORS: tuple[type[Exception], ...]` (errors printed as `error: <message>` with exit code 1 instead of a traceback).

This task is verified by Checkpoint 1 on the real TV, not by unit tests: the probe commands are thin wrappers over the already-tested client.

- [ ] **Step 1: Create the CLI files**

```python
# src/tvhub/__main__.py
from .cli import main

main()
```

```python
# src/tvhub/cli/common.py
"""Factories and error policy shared by CLI commands."""

from ..config import Config
from ..roku import Roku, RokuError, RokuUnreachable

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (RokuError,)


def make_roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)
```

```python
# src/tvhub/cli/probe.py
"""`tvhub probe`: talk to the TV directly, to establish real-device facts."""

import argparse
import time

from ..config import Config
from ..roku import Roku, RokuError, discover
from .common import make_roku

POLL_INTERVAL_S = 2.0
KEY_INTERVAL_S = 0.5
POST_LAUNCH_WAIT_S = 2.0


def register(sub: argparse._SubParsersAction) -> None:
    probe = sub.add_parser("probe", help="talk to the TV directly")
    psub = probe.add_subparsers(dest="probe_cmd", required=True)

    psub.add_parser("discover", help="find a Roku on the LAN via SSDP").set_defaults(func=_discover)
    psub.add_parser("info", help="device info and installed apps").set_defaults(func=_info)

    launch = psub.add_parser("launch", help="launch a channel, then watch the player state")
    launch.add_argument("channel")
    launch.add_argument("--content-id")
    launch.add_argument("--media-type", default="movie")
    launch.add_argument("--key", help="key to press 2 s after launch, e.g. Select or Play")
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
        time.sleep(POST_LAUNCH_WAIT_S)
        roku.keypress(args.key)
        print(f"pressed {args.key}")
    _poll(roku, args.seconds)


def _keys(config: Config, args: argparse.Namespace) -> None:
    roku = make_roku(config)
    for key in args.keys:
        roku.keypress(key)
        print(f"pressed {key}")
        time.sleep(KEY_INTERVAL_S)


def _watch(config: Config, args: argparse.Namespace) -> None:
    _poll(make_roku(config), args.seconds)
```

```python
# src/tvhub/cli/__init__.py
"""tvhub command line. Each command group is a module with register(sub)."""

import argparse
import logging
import os
import sys
from pathlib import Path

from ..config import load_config
from . import probe
from .common import EXPECTED_ERRORS

COMMANDS = (probe,)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="tvhub")
    parser.add_argument("--config", type=Path, default=Path(os.environ.get("TVHUB_CONFIG", "config.toml")))
    sub = parser.add_subparsers(dest="cmd", required=True)
    for command in COMMANDS:
        command.register(sub)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        args.func(load_config(args.config), args)
    except EXPECTED_ERRORS as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
```

- [ ] **Step 2: Check the CLI parses and the suite is green**

Run: `uv run tvhub probe --help`
Expected: usage listing `discover`, `info`, `launch`, `keys`, `watch`.
Run: `uv run tvhub --config nope.toml probe info`
Expected: `error: tv_ip is not set in config.toml (run: tvhub probe discover)` and exit code 1.
Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 3: Commit**

```bash
git add src/tvhub/__main__.py src/tvhub/cli
git commit -m "feat: add CLI skeleton with tvhub probe"
```

---

### Checkpoint 1 — real TV, Tubi (controller + user)

- [ ] **C1.1 Configure.** Copy `config.example.toml` to `config.toml`. Run `uv run tvhub probe discover`; set `tv_ip` to the printed IP (or the TV's Settings > Network > About).
- [ ] **C1.2 Device.** Run `uv run tvhub probe info`. Record Roku OS version and the Tubi app id (expected `41468`). If it fails with "TV refused control", the user enables *Control by mobile apps* and re-runs.
- [ ] **C1.3 Keys.** Run `uv run tvhub probe keys Home Down Down Up`. User confirms the TV reacted.
- [ ] **C1.4 Tubi deep link.** Find a Tubi film id: `lbd watch https://letterboxd.com/film/night-of-the-living-dead/ --format json` (or open a film on tubitv.com; the URL is `tubitv.com/movies/<id>/…`). Run `uv run tvhub probe launch 41468 --content-id <id>`. User reports what the TV shows; the probe prints the player state.
- [ ] **C1.5 Post-launch key.** If the film's detail page opened without playing, re-run with `--key Play`, then `--key Select`. Record which key (or none) starts playback.
- [ ] **C1.6 Player reporting.** From the probe output, record whether Tubi reports `pos`/`duration`.
- [ ] **C1.7 Record.** Ledger: Roku OS version, Tubi app id, deep link works yes/no, post-launch key, progress reported yes/no. **Gate:** if the Tubi deep link does not open the film, stop and choose another first service with the user before Iteration 3.

---

## Iteration 2 — Letterboxd integration

### Task 2.1: Models and the `lbd` wrapper

**Files:**
- Create: `src/tvhub/models.py`, `src/tvhub/letterboxd.py`, `tests/fixtures/lbd_film_notld.json` (recorded), `tests/fixtures/lbd_watch.json`
- Test: `tests/test_letterboxd.py`

**Interfaces:**
- Produces: in `tvhub.models`: `FilmInfo(slug: str, title: str, year: int | None, poster_url: str | None, runtime: int | None, director: str | None)`, `StreamOffer(service_id: str, service_name: str, target_url: str)`, `LogRequest(watched_date: date, rating: float | None = None, review: str | None = None, liked: bool = False, rewatch: bool = False, tags: tuple[str, ...] = ())`. In `tvhub.letterboxd`: `Runner = Callable[[list[str]], str]`; `subprocess_runner(exe: str = "lbd") -> Runner`; `Letterboxd(runner: Runner)` with `film(slug: str) -> FilmInfo`, `stream_offers(slug: str) -> list[StreamOffer]`, `log(slug: str, req: LogRequest, *, dry_run: bool = False) -> str` (returns lbd's stdout); `slug_from_ref(ref: str) -> str` (raises `ValueError`); `film_url(slug: str) -> str`; errors `LbdError(command: str, detail: str)` with attributes `command`, `detail`, and `LbdMissing(LbdError)`; constant `LBD_TIMEOUT_S = 60`.

- [ ] **Step 1: Record the film fixture from the real CLI** (from the bash tool, so the file is UTF-8)

Run: `lbd film night-of-the-living-dead --format json > tests/fixtures/lbd_film_notld.json`
Check: `uv run python -c "import json;d=json.load(open('tests/fixtures/lbd_film_notld.json',encoding='utf-8'));print(d['name'],d['year'],d['directors'],d['raw_json']['runTime'])"`
Expected: `Night of the Living Dead 1968 ['George A. Romero'] 96`. If the runtime printed differs, use the printed value in `test_film_parses_recorded_output`.

- [ ] **Step 2: Create `tests/fixtures/lbd_watch.json`** (shape observed from `lbd watch --format json` on 2026-12-16; `cx` payloads shortened)

```json
{
  "film": "example",
  "url": "https://letterboxd.com/film/example/",
  "services": [
    {
      "service": "Tubi TV",
      "service_id": "tubi-tv",
      "locale": "CA",
      "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Ftubitv.com%2Fmovies%2F675222&uct_country=ca",
      "options": [
        {"type": "stream", "label": "Play", "title": "Watch at Tubi TV CA",
         "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Ftubitv.com%2Fmovies%2F675222&uct_country=ca"}
      ],
      "option_types": ["stream"]
    },
    {
      "service": "Amazon Prime Video",
      "service_id": "amazon-prime-video",
      "locale": "CA",
      "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fapp.primevideo.com%2Fdetail%3Fgti%3Damzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2&uct_country=ca",
      "options": [
        {"type": "stream", "label": "Play", "title": "Watch at Amazon Prime Video CA",
         "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fapp.primevideo.com%2Fdetail%3Fgti%3Damzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2&uct_country=ca"}
      ],
      "option_types": ["stream"]
    },
    {
      "service": "Amazon Video",
      "service_id": "amazon-video",
      "locale": "CA",
      "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fapp.primevideo.com%2Fdetail%3Fgti%3Damzn1.dv.gti.f60cf07a-7363-411e-9f4a-b93b568ef3d3",
      "options": [
        {"type": "rent", "label": "Rent", "title": "Rent from Amazon Video",
         "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fapp.primevideo.com%2Fdetail%3Fgti%3Damzn1.dv.gti.f60cf07a-7363-411e-9f4a-b93b568ef3d3"}
      ],
      "option_types": ["rent"]
    },
    {
      "service": "Crave",
      "service_id": "crave",
      "locale": "CA",
      "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fwww.crave.ca%2Fen%2Fmovie%2Foppenheimer-61743",
      "options": [
        {"type": "stream", "label": "Play", "title": "Watch at Crave CA",
         "url": "https://click.justwatch.com/a?cx=e30&r=https%3A%2F%2Fwww.crave.ca%2Fen%2Fmovie%2Foppenheimer-61743"}
      ],
      "option_types": ["stream"]
    },
    {
      "service": "Netflix",
      "service_id": "netflix",
      "locale": "CA",
      "url": "https://www.netflix.com/title/81928701",
      "options": [
        {"type": "stream", "label": "Play", "title": "Watch at Netflix", "url": "https://www.netflix.com/title/81928701"}
      ],
      "option_types": ["stream"]
    }
  ]
}
```

- [ ] **Step 3: Write failing tests `tests/test_letterboxd.py`**

```python
import json
from datetime import date
from pathlib import Path

import pytest

from tvhub.letterboxd import Letterboxd, LbdError, film_url, slug_from_ref
from tvhub.models import LogRequest, StreamOffer

FIXTURES = Path(__file__).parent / "fixtures"


class FakeRunner:
    def __init__(self, outputs: dict[str, str] | None = None) -> None:
        self.outputs = outputs or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.outputs.get(args[0], "")


def test_slug_from_ref() -> None:
    assert slug_from_ref("https://letterboxd.com/film/night-of-the-living-dead/") == "night-of-the-living-dead"
    assert slug_from_ref("letterboxd.com/film/drive-2011") == "drive-2011"
    assert slug_from_ref("  the-thing  ") == "the-thing"
    with pytest.raises(ValueError):
        slug_from_ref("The Thing")


def test_film_parses_recorded_output() -> None:
    runner = FakeRunner({"film": (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")})
    info = Letterboxd(runner).film("night-of-the-living-dead")
    assert runner.calls == [["film", "night-of-the-living-dead", "--format", "json"]]
    assert info.slug == "night-of-the-living-dead"
    assert info.title == "Night of the Living Dead"
    assert info.year == 1968
    assert info.director == "George A. Romero"
    assert info.runtime == 96
    assert info.poster_url == "https://letterboxd.com/film/night-of-the-living-dead/image-230/"


def test_film_unexpected_output_raises() -> None:
    runner = FakeRunner({"film": json.dumps({"slug": "x"})})
    with pytest.raises(LbdError) as exc:
        Letterboxd(runner).film("x")
    assert "name" in exc.value.detail


def test_film_invalid_json_raises() -> None:
    with pytest.raises(LbdError):
        Letterboxd(FakeRunner({"film": "Error: nope"})).film("x")


def test_stream_offers_decodes_targets_and_skips_rentals() -> None:
    runner = FakeRunner({"watch": (FIXTURES / "lbd_watch.json").read_text(encoding="utf-8")})
    offers = Letterboxd(runner).stream_offers("example")
    assert runner.calls == [["watch", "https://letterboxd.com/film/example/", "--format", "json"]]
    assert offers == [
        StreamOffer("tubi-tv", "Tubi TV", "https://tubitv.com/movies/675222"),
        StreamOffer(
            "amazon-prime-video",
            "Amazon Prime Video",
            "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
        ),
        StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743"),
        StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701"),
    ]


def test_log_builds_full_command() -> None:
    runner = FakeRunner()
    req = LogRequest(date(2026, 12, 16), rating=4.5, review="Great.", liked=True, rewatch=True, tags=("horror", "classic"))
    Letterboxd(runner).log("the-thing", req)
    assert runner.calls == [[
        "log", film_url("the-thing"), "--date", "2026-12-16",
        "--rating", "4.5", "--review", "Great.", "--tags", "horror,classic", "--rewatch", "--like",
    ]]


def test_log_minimal_dry_run() -> None:
    runner = FakeRunner({"log": '{"method": "POST"}'})
    out = Letterboxd(runner).log("the-thing", LogRequest(date(2026, 12, 16), rating=4.0), dry_run=True)
    assert runner.calls == [["log", film_url("the-thing"), "--date", "2026-12-16", "--rating", "4", "--dry-run"]]
    assert out == '{"method": "POST"}'
```

- [ ] **Step 4: Run tests to verify they fail**

Run: `uv run pytest tests/test_letterboxd.py -v`
Expected: FAIL with `ModuleNotFoundError` for `tvhub.letterboxd` or `tvhub.models`.

- [ ] **Step 5: Implement `src/tvhub/models.py`**

```python
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class FilmInfo:
    slug: str
    title: str
    year: int | None
    poster_url: str | None
    runtime: int | None
    director: str | None


@dataclass(frozen=True)
class StreamOffer:
    """One 'stream' option from `lbd watch`, with the service's own URL."""

    service_id: str  # lbd/JustWatch id, e.g. "tubi-tv", "amazon-prime-video", "crave"
    service_name: str
    target_url: str


@dataclass(frozen=True)
class LogRequest:
    watched_date: date
    rating: float | None = None
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: tuple[str, ...] = ()
```

- [ ] **Step 6: Implement `src/tvhub/letterboxd.py`**

```python
"""Letterboxd access through the `lbd` CLI (subprocess only)."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

from .models import FilmInfo, LogRequest, StreamOffer

Runner = Callable[[list[str]], str]
LBD_TIMEOUT_S = 60
_URL_SLUG_RE = re.compile(r"letterboxd\.com/film/([a-z0-9-]+)")
_BARE_SLUG_RE = re.compile(r"^[a-z0-9-]+$")


class LbdError(Exception):
    def __init__(self, command: str, detail: str) -> None:
        super().__init__(f"lbd {command}: {detail}")
        self.command = command
        self.detail = detail


class LbdMissing(LbdError):
    pass


def slug_from_ref(ref: str) -> str:
    ref = ref.strip()
    if m := _URL_SLUG_RE.search(ref):
        return m.group(1)
    if _BARE_SLUG_RE.match(ref):
        return ref
    raise ValueError(f"not a Letterboxd film URL or slug: {ref!r}")


def film_url(slug: str) -> str:
    return f"https://letterboxd.com/film/{slug}/"


def subprocess_runner(exe: str = "lbd") -> Runner:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def run(args: list[str]) -> str:
        command = " ".join(args)
        try:
            proc = subprocess.run(
                [exe, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=LBD_TIMEOUT_S,
            )
        except FileNotFoundError as e:
            raise LbdMissing(command, f"{exe!r} not found on PATH") from e
        except subprocess.TimeoutExpired as e:
            raise LbdError(command, f"timed out after {LBD_TIMEOUT_S}s") from e
        if proc.returncode != 0:
            raise LbdError(command, (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}")
        return proc.stdout

    return run


def _target_url(url: str) -> str:
    """JustWatch click-out URLs carry the service URL in their `r` parameter."""
    r = parse_qs(urlsplit(url).query).get("r")
    return r[0] if r else url


class Letterboxd:
    def __init__(self, runner: Runner) -> None:
        self._run = runner

    def _json(self, args: list[str]) -> Any:
        out = self._run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise LbdError(" ".join(args), f"invalid JSON output: {e}") from e

    def film(self, slug: str) -> FilmInfo:
        args = ["film", slug, "--format", "json"]
        data = self._json(args)
        try:
            raw = data.get("raw_json") or {}
            directors = data.get("directors") or []
            return FilmInfo(
                slug=data["slug"],
                title=data["name"],
                year=data.get("year"),
                poster_url=(data.get("poster_urls") or {}).get("image230"),
                runtime=raw.get("runTime"),
                director=", ".join(directors) or None,
            )
        except (KeyError, TypeError, AttributeError) as e:
            raise LbdError(" ".join(args), f"unexpected output, missing {e}") from e

    def stream_offers(self, slug: str) -> list[StreamOffer]:
        args = ["watch", film_url(slug), "--format", "json"]
        data = self._json(args)
        try:
            return [
                StreamOffer(service_id=svc["service_id"], service_name=svc["service"], target_url=_target_url(opt["url"]))
                for svc in data["services"]
                for opt in svc.get("options", [])
                if opt["type"] == "stream"
            ]
        except (KeyError, TypeError, AttributeError) as e:
            raise LbdError(" ".join(args), f"unexpected output, missing {e}") from e

    def log(self, slug: str, req: LogRequest, *, dry_run: bool = False) -> str:
        args = ["log", film_url(slug), "--date", req.watched_date.isoformat()]
        if req.rating is not None:
            args += ["--rating", f"{req.rating:g}"]
        if req.review:
            args += ["--review", req.review]
        if req.tags:
            args += ["--tags", ",".join(req.tags)]
        if req.rewatch:
            args.append("--rewatch")
        if req.liked:
            args.append("--like")
        if dry_run:
            args.append("--dry-run")
        return self._run(args)
```

- [ ] **Step 7: Run tests to verify they pass**

Run: `uv run pytest tests/test_letterboxd.py -v`
Expected: 7 passed.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/models.py src/tvhub/letterboxd.py tests/test_letterboxd.py tests/fixtures
git commit -m "feat: add lbd-backed Letterboxd wrapper"
```

---

### Task 2.2: `tvhub lb` CLI

**Files:**
- Create: `src/tvhub/cli/lb.py`
- Modify: `src/tvhub/cli/common.py`, `src/tvhub/cli/__init__.py`

**Interfaces:**
- Consumes: `Letterboxd`, `subprocess_runner`, `slug_from_ref`, `LbdError`; `LogRequest`.
- Produces: `cli.common.make_letterboxd(config: Config) -> Letterboxd`; `EXPECTED_ERRORS` extended with `LbdError` and `ValueError`; commands `tvhub lb film <ref>`, `tvhub lb offers <ref>`, `tvhub lb log <ref> [--date YYYY-MM-DD] [--rating R] [--review TEXT] [--tags a,b] [--like] [--rewatch] [--post]` (dry-run unless `--post`).

Verified by Checkpoint 2 against the real `lbd`.

- [ ] **Step 1: Replace `src/tvhub/cli/common.py`**

```python
"""Factories and error policy shared by CLI commands."""

from ..config import Config
from ..letterboxd import Letterboxd, LbdError, subprocess_runner
from ..roku import Roku, RokuError, RokuUnreachable

# Failures the CLI reports as one line instead of a traceback.
EXPECTED_ERRORS: tuple[type[Exception], ...] = (RokuError, LbdError, ValueError)


def make_roku(config: Config) -> Roku:
    if not config.tv_ip:
        raise RokuUnreachable("tv_ip is not set in config.toml (run: tvhub probe discover)")
    return Roku(config.tv_ip)


def make_letterboxd(config: Config) -> Letterboxd:
    return Letterboxd(subprocess_runner(config.lbd))
```

- [ ] **Step 2: Create `src/tvhub/cli/lb.py`**

```python
"""`tvhub lb`: exercise the Letterboxd integration directly."""

import argparse
from datetime import date

from ..config import Config
from ..letterboxd import slug_from_ref
from ..models import LogRequest
from .common import make_letterboxd


def register(sub: argparse._SubParsersAction) -> None:
    lb = sub.add_parser("lb", help="Letterboxd via lbd")
    lsub = lb.add_subparsers(dest="lb_cmd", required=True)

    film = lsub.add_parser("film", help="film details")
    film.add_argument("ref", help="Letterboxd film URL or slug")
    film.set_defaults(func=_film)

    offers = lsub.add_parser("offers", help="streaming offers with the services' own URLs")
    offers.add_argument("ref")
    offers.set_defaults(func=_offers)

    log = lsub.add_parser("log", help="log a diary entry (dry-run unless --post)")
    log.add_argument("ref")
    log.add_argument("--date", type=date.fromisoformat, default=date.today())
    log.add_argument("--rating", type=float)
    log.add_argument("--review")
    log.add_argument("--tags", default="")
    log.add_argument("--like", action="store_true")
    log.add_argument("--rewatch", action="store_true")
    log.add_argument("--post", action="store_true", help="really post to Letterboxd")
    log.set_defaults(func=_log)


def _film(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    print(f"{info.title} ({info.year}) · {info.director} · {info.runtime} min")
    print(f"slug: {info.slug}")
    print(f"poster: {info.poster_url}")


def _offers(config: Config, args: argparse.Namespace) -> None:
    offers = make_letterboxd(config).stream_offers(slug_from_ref(args.ref))
    if not offers:
        print("no streaming offers")
    for offer in offers:
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}")


def _log(config: Config, args: argparse.Namespace) -> None:
    req = LogRequest(
        watched_date=args.date,
        rating=args.rating,
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=tuple(t.strip() for t in args.tags.split(",") if t.strip()),
    )
    out = make_letterboxd(config).log(slug_from_ref(args.ref), req, dry_run=not args.post)
    print(out.strip() or ("posted" if args.post else "dry run: no output"))
```

- [ ] **Step 3: In `src/tvhub/cli/__init__.py`, register the module**

Change `from . import probe` to `from . import lb, probe` and `COMMANDS = (probe,)` to `COMMANDS = (probe, lb)`.

- [ ] **Step 4: Check**

Run: `uv run tvhub lb --help` — Expected: `film`, `offers`, `log`.
Run: `uv run tvhub lb film "The Thing"` — Expected: `error: not a Letterboxd film URL or slug: 'The Thing'`, exit code 1.
Run: `uv run pytest -v` — Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/cli
git commit -m "feat: add tvhub lb commands"
```

---

### Task 2.3: JustWatch offers, TMDB id, unknown-film guard

Added after Checkpoint 2 found that `lbd watch` returns only 5 random services per call (Letterboxd's full list is behind Letterboxd Pro) and that `lbd film` returns placeholder data for a non-existent slug instead of failing. User decision: stream offers come from the JustWatch GraphQL API; Letterboxd stays the source of film identity and the logging target.

**Files:**
- Create: `src/tvhub/justwatch.py`, `src/tvhub/cli/jw.py`
- Modify: `src/tvhub/config.py`, `config.example.toml`, `tests/test_config.py`, `src/tvhub/models.py`, `src/tvhub/letterboxd.py`, `src/tvhub/cli/lb.py`, `src/tvhub/cli/common.py`, `src/tvhub/cli/__init__.py`, `tests/test_letterboxd.py`
- Delete: `tests/fixtures/lbd_watch.json`
- Test: `tests/test_justwatch.py`, `tests/test_letterboxd.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: `FilmInfo`, `StreamOffer`; `Letterboxd`, `LbdError`.
- Produces:
  - `Config.country: str = "CA"` (JustWatch country code).
  - `FilmInfo` gains a last field `tmdb_id: int | None`.
  - `LbdNotFound(LbdError)` raised by `Letterboxd.film()` when Letterboxd has no such film.
  - `Letterboxd.film(slug)` now makes two `lbd` calls: `film <slug> --format json`, then `web get /film/<slug>/ --format raw` to read `data-tmdb-id`.
  - `Letterboxd.stream_offers` and `tvhub lb offers` are **removed** (clean cutover to JustWatch).
  - `tvhub.justwatch`: `JW_URL = "https://apis.justwatch.com/graphql"`, `JW_TIMEOUT_S = 10.0`, `PLAYABLE_MONETIZATION = frozenset({"FLATRATE", "FREE", "ADS"})`, `JustWatchError(Exception)`, `JustWatch(country: str = "CA", language: str = "en", transport: httpx.BaseTransport | None = None)` with `find_id(title: str, year: int | None, tmdb_id: int | None) -> str | None` and `offers(jw_id: str) -> list[StreamOffer]`.
  - `StreamOffer` now carries JustWatch data: `service_id` = package `technicalName` (e.g. `tubitv`, `amazonprimevideo`, `amazonprimevideowithads`), `service_name` = package `clearName`, `target_url` = `standardWebURL`. Only playable monetization types are returned, de-duplicated by (`service_id`, `target_url`), in API order.
  - `cli.common.make_justwatch(config: Config) -> JustWatch`; `EXPECTED_ERRORS` gains `JustWatchError`; command `tvhub jw offers <ref>`.

`find_id` matching rule: search JustWatch for the title (movies only, first 10 results). If `tmdb_id` is known, return the result whose `externalIds.tmdbId` equals `str(tmdb_id)`, or `None` if none does. Without a TMDB id, return the first result whose title matches case-insensitively and whose release year equals `year`, else `None`. Never fall back to "first result".

- [ ] **Step 1: Write failing tests**

Replace `tests/test_config.py::test_missing_file_gives_defaults` and `test_values_are_read` with:

```python
def test_missing_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "nope.toml")
    assert cfg == Config()
    assert cfg.port == 8765
    assert cfg.services == DEFAULT_SERVICES
    assert cfg.country == "CA"


def test_values_are_read(tmp_path: Path) -> None:
    p = tmp_path / "config.toml"
    p.write_text(
        'tv_ip = "10.0.0.5"\nport = 9000\ndb_path = "x/y.db"\nservices = ["tubi"]\nlbd = "C:/bin/lbd.exe"\ncountry = "US"\n',
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg.tv_ip == "10.0.0.5"
    assert cfg.port == 9000
    assert cfg.db_path == Path("x/y.db")
    assert cfg.services == ("tubi",)
    assert cfg.lbd == "C:/bin/lbd.exe"
    assert cfg.host == "0.0.0.0"
    assert cfg.country == "US"
```

In `tests/test_letterboxd.py`: delete `test_stream_offers_decodes_targets_and_skips_rentals`, remove `StreamOffer` from the models import, and replace `test_film_parses_recorded_output`, `test_film_unexpected_output_raises` and `test_film_invalid_json_raises` with:

```python
PAGE_HTML = '<body class="film backdropped" data-tmdb-id="10331" data-tmdb-type="movie">'


def film_runner(film_json: str, page: str = PAGE_HTML) -> FakeRunner:
    return FakeRunner({"film": film_json, "web": page})


def test_film_parses_recorded_output_and_tmdb_id() -> None:
    runner = film_runner((FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8"))
    info = Letterboxd(runner).film("night-of-the-living-dead")
    assert runner.calls == [
        ["film", "night-of-the-living-dead", "--format", "json"],
        ["web", "get", "/film/night-of-the-living-dead/", "--format", "raw"],
    ]
    assert info.slug == "night-of-the-living-dead"
    assert info.title == "Night of the Living Dead"
    assert info.year == 1968
    assert info.director == "George A. Romero"
    assert info.runtime == 96
    assert info.poster_url == "https://letterboxd.com/film/night-of-the-living-dead/image-230/"
    assert info.tmdb_id == 10331


def test_film_without_tmdb_id_on_page() -> None:
    runner = film_runner((FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8"), page="<body>")
    assert Letterboxd(runner).film("night-of-the-living-dead").tmdb_id is None


def test_unknown_film_raises_not_found() -> None:
    # Observed for the non-existent slug charade-1963: lbd returns placeholders instead of failing.
    placeholder = json.dumps({"name": "Charade 1963", "year": None, "slug": "charade-1963", "uid": None,
                              "lid": None, "directors": [], "raw_json": {}})
    runner = film_runner(placeholder)
    with pytest.raises(LbdNotFound):
        Letterboxd(runner).film("charade-1963")
    assert runner.calls == [["film", "charade-1963", "--format", "json"]]


def test_film_unexpected_output_raises() -> None:
    runner = film_runner(json.dumps({"slug": "x", "uid": "film:1"}))
    with pytest.raises(LbdError) as exc:
        Letterboxd(runner).film("x")
    assert "name" in exc.value.detail


def test_film_invalid_json_raises() -> None:
    with pytest.raises(LbdError):
        Letterboxd(film_runner("Error: nope")).film("x")
```

and change the import line to `from tvhub.letterboxd import Letterboxd, LbdError, LbdNotFound, film_url, slug_from_ref`.

Create `tests/test_justwatch.py`:

```python
import json

import httpx
import pytest

from tvhub.justwatch import JustWatch, JustWatchError
from tvhub.models import StreamOffer

SEARCH = {
    "data": {"popularTitles": {"edges": [
        {"node": {"id": "tm1538012", "content": {"title": "The Christmas Charade", "originalReleaseYear": 2024,
                                                 "externalIds": {"tmdbId": "1359867"}}}},
        {"node": {"id": "tm28600", "content": {"title": "Charade", "originalReleaseYear": 1963,
                                               "externalIds": {"tmdbId": "4808"}}}},
        {"node": {"id": "tm999", "content": {"title": "Charade", "originalReleaseYear": 2002,
                                             "externalIds": {"tmdbId": None}}}},
    ]}}
}
OFFERS = {
    "data": {"node": {"offers": [
        {"monetizationType": "ADS", "standardWebURL": "https://tubitv.com/movies/682992",
         "package": {"clearName": "Tubi TV", "technicalName": "tubitv"}},
        {"monetizationType": "BUY", "standardWebURL": "https://app.primevideo.com/detail?gti=amzn1.dv.gti.5ab8",
         "package": {"clearName": "Amazon Video", "technicalName": "amazon"}},
        {"monetizationType": "FLATRATE", "standardWebURL": "https://app.primevideo.com/detail?gti=amzn1.dv.gti.30b6",
         "package": {"clearName": "Amazon Prime Video", "technicalName": "amazonprimevideo"}},
        {"monetizationType": "FREE", "standardWebURL": "https://www.hoopladigital.com/title/11490644",
         "package": {"clearName": "Hoopla", "technicalName": "hoopla"}},
        {"monetizationType": "FREE", "standardWebURL": "https://www.hoopladigital.com/title/11490644",
         "package": {"clearName": "Hoopla", "technicalName": "hoopla"}},
    ]}}
}


class FakeJustWatchApi:
    def __init__(self, responses: list[dict] | None = None, status: int = 200) -> None:
        self.responses = responses or []
        self.status = status
        self.requests: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(json.loads(request.content))
        return httpx.Response(self.status, json=self.responses.pop(0) if self.responses else {})


def make(api: FakeJustWatchApi) -> JustWatch:
    return JustWatch(country="CA", transport=httpx.MockTransport(api.handle))


def test_find_id_by_tmdb() -> None:
    api = FakeJustWatchApi([SEARCH])
    assert make(api).find_id("Charade", 1963, 4808) == "tm28600"
    variables = api.requests[0]["variables"]
    assert variables["q"] == "Charade" and variables["c"] == "CA"


def test_find_id_tmdb_mismatch_returns_none() -> None:
    assert make(FakeJustWatchApi([SEARCH])).find_id("Charade", 1963, 1) is None


def test_find_id_falls_back_to_title_and_year_without_tmdb() -> None:
    assert make(FakeJustWatchApi([SEARCH])).find_id("charade", 2002, None) == "tm999"
    assert make(FakeJustWatchApi([SEARCH])).find_id("Charade", 1999, None) is None


def test_offers_keep_playable_and_dedupe() -> None:
    api = FakeJustWatchApi([OFFERS])
    assert make(api).offers("tm28600") == [
        StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/682992"),
        StreamOffer("amazonprimevideo", "Amazon Prime Video", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.30b6"),
        StreamOffer("hoopla", "Hoopla", "https://www.hoopladigital.com/title/11490644"),
    ]
    assert api.requests[0]["variables"]["id"] == "tm28600"


def test_graphql_errors_raise() -> None:
    api = FakeJustWatchApi([{"errors": [{"message": "boom"}]}])
    with pytest.raises(JustWatchError, match="boom"):
        make(api).offers("tm1")


def test_http_error_raises() -> None:
    with pytest.raises(JustWatchError, match="503"):
        make(FakeJustWatchApi(status=503)).offers("tm1")


def test_unreachable_raises() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    with pytest.raises(JustWatchError):
        JustWatch(transport=httpx.MockTransport(down)).offers("tm1")


def test_unknown_node_gives_no_offers() -> None:
    assert make(FakeJustWatchApi([{"data": {"node": None}}])).offers("tm0") == []
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_config.py tests/test_letterboxd.py tests/test_justwatch.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'tvhub.justwatch'`, `ImportError: cannot import name 'LbdNotFound'`, missing `country`).

- [ ] **Step 3: Config** — in `src/tvhub/config.py` add the field `country: str = "CA"` after `lbd`, and in `load_config` add `country=data.get("country", defaults.country),`. In `config.example.toml` append:

```toml
# JustWatch country for streaming availability (ISO 3166-1 alpha-2)
country = "CA"
```

- [ ] **Step 4: Models** — in `src/tvhub/models.py`, add `tmdb_id: int | None` as the last field of `FilmInfo`, and replace the `StreamOffer` docstring/comment with:

```python
@dataclass(frozen=True)
class StreamOffer:
    """One playable offer from JustWatch."""

    service_id: str  # JustWatch package technicalName, e.g. "tubitv", "amazonprimevideo"
    service_name: str  # JustWatch package clearName
    target_url: str  # the service's own URL for the title
```

- [ ] **Step 5: Letterboxd** — in `src/tvhub/letterboxd.py`:
  - delete `stream_offers`, `_target_url`, and the now-unused imports (`parse_qs`, `urlsplit`, `StreamOffer`);
  - add after `LbdMissing`:

```python
class LbdNotFound(LbdError):
    pass
```

  - add the module constant `_TMDB_RE = re.compile(r'data-tmdb-id="(\d+)"')`;
  - replace `film` with:

```python
    def film(self, slug: str) -> FilmInfo:
        args = ["film", slug, "--format", "json"]
        data = self._json(args)
        try:
            if not data.get("uid"):
                # lbd answers a non-existent slug with placeholder data instead of failing.
                raise LbdNotFound(" ".join(args), f"Letterboxd has no film {slug!r}")
            raw = data.get("raw_json") or {}
            directors = data.get("directors") or []
            info_slug = data["slug"]
            title = data["name"]
        except (KeyError, TypeError, AttributeError) as e:
            raise LbdError(" ".join(args), f"unexpected output, missing {e}") from e
        page = self._run(["web", "get", f"/film/{info_slug}/", "--format", "raw"])
        tmdb = _TMDB_RE.search(page)
        return FilmInfo(
            slug=info_slug,
            title=title,
            year=data.get("year"),
            poster_url=(data.get("poster_urls") or {}).get("image230"),
            runtime=raw.get("runTime"),
            director=", ".join(directors) or None,
            tmdb_id=int(tmdb.group(1)) if tmdb else None,
        )
```

- [ ] **Step 6: Create `src/tvhub/justwatch.py`**

```python
"""Streaming availability from the JustWatch GraphQL API (unofficial, no key)."""

from typing import Any

import httpx

from .models import StreamOffer

JW_URL = "https://apis.justwatch.com/graphql"
JW_TIMEOUT_S = 10.0
PLAYABLE_MONETIZATION = frozenset({"FLATRATE", "FREE", "ADS"})

_SEARCH = """
query($c: Country!, $l: Language!, $q: String!) {
  popularTitles(country: $c, first: 10, filter: {searchQuery: $q, objectTypes: [MOVIE]}) {
    edges { node { id ... on Movie {
      content(country: $c, language: $l) { title originalReleaseYear externalIds { tmdbId } }
    } } }
  }
}"""

_OFFERS = """
query($id: ID!, $c: Country!) {
  node(id: $id) { ... on Movie {
    offers(country: $c, platform: WEB) {
      monetizationType standardWebURL package { clearName technicalName }
    }
  } }
}"""


class JustWatchError(Exception):
    pass


class JustWatch:
    def __init__(self, country: str = "CA", language: str = "en", transport: httpx.BaseTransport | None = None) -> None:
        self.country = country
        self.language = language
        self._client = httpx.Client(timeout=JW_TIMEOUT_S, transport=transport)

    def _query(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._client.post(JW_URL, json={"query": query, "variables": variables})
        except httpx.TransportError as e:
            raise JustWatchError(f"JustWatch unreachable: {e}") from e
        if resp.status_code != 200:
            raise JustWatchError(f"JustWatch HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError as e:
            raise JustWatchError(f"JustWatch returned invalid JSON: {e}") from e
        if body.get("errors"):
            raise JustWatchError("JustWatch: " + "; ".join(str(err.get("message")) for err in body["errors"]))
        return body.get("data") or {}

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> str | None:
        data = self._query(_SEARCH, {"c": self.country, "l": self.language, "q": title})
        nodes = [edge["node"] for edge in (data.get("popularTitles") or {}).get("edges", [])]
        if tmdb_id is not None:
            wanted = str(tmdb_id)
            return next(
                (n["id"] for n in nodes if (n.get("content") or {}).get("externalIds", {}).get("tmdbId") == wanted),
                None,
            )
        for node in nodes:
            content = node.get("content") or {}
            if (content.get("title") or "").casefold() == title.casefold() and content.get("originalReleaseYear") == year:
                return node["id"]
        return None

    def offers(self, jw_id: str) -> list[StreamOffer]:
        data = self._query(_OFFERS, {"id": jw_id, "c": self.country})
        node = data.get("node") or {}
        result: list[StreamOffer] = []
        seen: set[tuple[str, str]] = set()
        for offer in node.get("offers") or []:
            if offer.get("monetizationType") not in PLAYABLE_MONETIZATION:
                continue
            package = offer.get("package") or {}
            key = (package.get("technicalName", ""), offer.get("standardWebURL", ""))
            if not all(key) or key in seen:
                continue
            seen.add(key)
            result.append(StreamOffer(service_id=key[0], service_name=package.get("clearName", key[0]), target_url=key[1]))
        return result
```

- [ ] **Step 7: CLI** — in `src/tvhub/cli/lb.py` delete the `offers` subparser and `_offers`. In `src/tvhub/cli/common.py` add `from ..justwatch import JustWatch, JustWatchError`, extend `EXPECTED_ERRORS` with `JustWatchError`, and append:

```python
def make_justwatch(config: Config) -> JustWatch:
    return JustWatch(country=config.country)
```

Create `src/tvhub/cli/jw.py`:

```python
"""`tvhub jw`: exercise the JustWatch integration directly."""

import argparse

from ..config import Config
from ..letterboxd import slug_from_ref
from .common import make_justwatch, make_letterboxd


def register(sub: argparse._SubParsersAction) -> None:
    jw = sub.add_parser("jw", help="streaming availability via JustWatch")
    jsub = jw.add_subparsers(dest="jw_cmd", required=True)
    offers = jsub.add_parser("offers", help="playable offers for a Letterboxd film")
    offers.add_argument("ref", help="Letterboxd film URL or slug")
    offers.set_defaults(func=_offers)


def _offers(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    jw = make_justwatch(config)
    jw_id = jw.find_id(info.title, info.year, info.tmdb_id)
    print(f"{info.title} ({info.year}) · tmdb {info.tmdb_id} · justwatch {jw_id}")
    if jw_id is None:
        print("not found on JustWatch")
        return
    offers = jw.offers(jw_id)
    if not offers:
        print(f"no playable offers in {config.country}")
    for offer in offers:
        print(f"{offer.service_id}\t{offer.service_name}\t{offer.target_url}")
```

In `src/tvhub/cli/__init__.py`: `from . import jw, lb, probe` and `COMMANDS = (probe, lb, jw)`.

- [ ] **Step 8: Delete the obsolete fixture** — `git rm tests/fixtures/lbd_watch.json`.

- [ ] **Step 9: Run tests to verify they pass**

Run: `uv run pytest -v`
Expected: all pass (config 2, roku 12, letterboxd 8, justwatch 8).
Run: `uv run tvhub lb --help` — Expected: `film`, `log` (no `offers`).
Run: `uv run tvhub jw --help` — Expected: `offers`.

- [ ] **Step 10: Commit**

```bash
git add -A src tests config.example.toml
git commit -m "feat: get streaming offers from JustWatch; reject unknown Letterboxd films"
```

---

### Checkpoint 2 — real Letterboxd (controller + user)

- [ ] **C2.1** `uv run tvhub lb film https://letterboxd.com/film/night-of-the-living-dead/` prints title, year, director, runtime.
- [ ] **C2.2** `uv run tvhub jw offers charade` prints `tmdb 4808 · justwatch tm28600` and a `tubitv` line with `https://tubitv.com/movies/682992`; repeated 3 times, the offer list is identical each time. `uv run tvhub jw offers aftersun` shows a `tubitv` line. `uv run tvhub lb film charade-1963` prints `error: … Letterboxd has no film 'charade-1963'`.
- [ ] **C2.3** `uv run tvhub lb log <film> --rating 4 --review "test"` prints lbd's dry-run request (`"method": "POST"`, `diaryDetails.diaryDate` = today).
- [ ] **C2.4** With the user's choice of film, rating and review: `uv run tvhub lb log <film> ... --post`. User confirms the entry on letterboxd.com. (If the user prefers not to post yet, record that and move the real post to Checkpoint 4.)
- [ ] **C2.5 Record** results in the ledger. **Gate:** C2.1–C2.3 must pass.

---

## Iteration 3 — Letterboxd → Tubi on the TV

### Task 3.1: Resolver rules (Tubi) and `tvhub play`

**Files:**
- Create: `src/tvhub/resolver.py`, `src/tvhub/cli/play.py`
- Modify: `src/tvhub/cli/__init__.py`
- Test: `tests/test_resolver.py`

**Interfaces:**
- Consumes: `StreamOffer`; `make_roku`, `make_letterboxd`, `make_justwatch`; `slug_from_ref`; `JustWatch.find_id/offers`.
- Produces: `ServiceRule` dataclass (`id: str`, `name: str`, `channel_id: str | None`, `app_name_re: str`, `offer_service_re: str`, `url_re: str`, `media_type: str = "movie"`, `post_launch_key: str | None = None`); `RULES: tuple[ServiceRule, ...]` (only `tubi` in this iteration); `rule_for(service_id: str) -> ServiceRule` (raises `KeyError` for unknown ids); `offered_services(offers: list[StreamOffer]) -> set[str]`; `links_from_offers(offers: list[StreamOffer]) -> dict[str, tuple[str, str]]` (tvhub service id → (content_id, media_type)); `POST_LAUNCH_WAIT_S = 2.0` in `cli/play.py`; command `tvhub play <ref> [--dry-run]`.

**Values from Checkpoints 1–2:** Tubi's `post_launch_key` is `None` (C1: the deep link starts playback on its own). Tubi's JustWatch `technicalName` is `tubitv` (C2).

- [ ] **Step 1: Write failing tests `tests/test_resolver.py`**

```python
from tvhub.models import StreamOffer
from tvhub.resolver import RULES, links_from_offers, offered_services, rule_for

TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222")
TUBI_NO_ID = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/")
PRIME = StreamOffer(
    "amazonprimevideo", "Amazon Prime Video",
    "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
)
NETFLIX = StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701")


def test_tubi_rule() -> None:
    rule = rule_for("tubi")
    assert rule.channel_id == "41468"
    assert rule in RULES


def test_links_from_offers_extracts_tubi_id_and_ignores_unknown_services() -> None:
    assert links_from_offers([NETFLIX, PRIME, TUBI]) == {"tubi": ("675222", "movie")}


def test_offer_without_id_is_offered_but_has_no_link() -> None:
    assert links_from_offers([TUBI_NO_ID]) == {}
    assert offered_services([TUBI_NO_ID, NETFLIX]) == {"tubi"}


def test_first_matching_offer_wins() -> None:
    second = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/111")
    assert links_from_offers([TUBI, second]) == {"tubi": ("675222", "movie")}
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_resolver.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tvhub.resolver'`.

- [ ] **Step 3: Implement `src/tvhub/resolver.py`**

```python
"""Per-service deep-link rules and play-plan ordering. Pure: no I/O."""

import re
from dataclasses import dataclass

from .models import StreamOffer


@dataclass(frozen=True)
class ServiceRule:
    id: str
    name: str
    channel_id: str | None  # None: found in /query/apps by app_name_re
    app_name_re: str
    offer_service_re: str  # matched against JustWatch's package technicalName
    url_re: str  # group 1 = Roku contentId
    media_type: str = "movie"
    post_launch_key: str | None = None


RULES: tuple[ServiceRule, ...] = (
    ServiceRule(
        id="tubi",
        name="Tubi",
        channel_id="41468",
        app_name_re=r"^Tubi",
        offer_service_re=r"^tubitv$",
        url_re=r"tubitv\.com/movies/(\d+)",
        post_launch_key=None,  # Checkpoint 1: the deep link starts playback without a key
    ),
)
_BY_ID = {r.id: r for r in RULES}


def rule_for(service_id: str) -> ServiceRule:
    return _BY_ID[service_id]


def _rule_for_offer(offer: StreamOffer) -> ServiceRule | None:
    return next((r for r in RULES if re.search(r.offer_service_re, offer.service_id)), None)


def offered_services(offers: list[StreamOffer]) -> set[str]:
    return {rule.id for o in offers if (rule := _rule_for_offer(o)) is not None}


def links_from_offers(offers: list[StreamOffer]) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for offer in offers:
        rule = _rule_for_offer(offer)
        if rule is None or rule.id in found:
            continue
        if m := re.search(rule.url_re, offer.target_url):
            found[rule.id] = (m.group(1), rule.media_type)
    return found
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_resolver.py -v`
Expected: 4 passed.

- [ ] **Step 5: Create `src/tvhub/cli/play.py`**

```python
"""`tvhub play`: Letterboxd film → deep link on the TV."""

import argparse
import time

from ..config import Config
from ..letterboxd import slug_from_ref
from ..resolver import links_from_offers, rule_for
from .common import make_justwatch, make_letterboxd, make_roku

POST_LAUNCH_WAIT_S = 2.0


def register(sub: argparse._SubParsersAction) -> None:
    play = sub.add_parser("play", help="start a Letterboxd film on the TV")
    play.add_argument("ref", help="Letterboxd film URL or slug")
    play.add_argument("--dry-run", action="store_true", help="resolve only, do not touch the TV")
    play.set_defaults(func=_play)


def _play(config: Config, args: argparse.Namespace) -> None:
    info = make_letterboxd(config).film(slug_from_ref(args.ref))
    jw = make_justwatch(config)
    jw_id = jw.find_id(info.title, info.year, info.tmdb_id)
    offers = jw.offers(jw_id) if jw_id else []
    links = links_from_offers(offers)
    print(f"{info.title} ({info.year})")
    service_id = next((s for s in config.services if s in links), None)
    if service_id is None:
        names = sorted({o.service_name for o in offers})
        print("not streaming on your services; streaming on: " + (", ".join(names) or "nothing"))
        return
    content_id, media_type = links[service_id]
    rule = rule_for(service_id)
    print(f"{rule.name}: channel {rule.channel_id}, contentId={content_id}, key={rule.post_launch_key}")
    if args.dry_run or rule.channel_id is None:
        return
    roku = make_roku(config)
    roku.launch(rule.channel_id, {"contentId": content_id, "mediaType": media_type})
    if rule.post_launch_key:
        time.sleep(POST_LAUNCH_WAIT_S)
        roku.keypress(rule.post_launch_key)
    print("launched")
```

- [ ] **Step 6: Register it** in `src/tvhub/cli/__init__.py`: `from . import jw, lb, play, probe` and `COMMANDS = (probe, lb, jw, play)`.

- [ ] **Step 7: Check**

Run: `uv run tvhub play charade --dry-run`
Expected: `Charade (1963)`, then either a `Tubi: channel 41468, contentId=682992, key=None` line or the "not streaming on your services" line (depends on today's catalog). This makes real read-only lbd and JustWatch calls and never touches the TV.
Run: `uv run pytest -v` — Expected: all pass.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/resolver.py src/tvhub/cli tests/test_resolver.py
git commit -m "feat: resolve Tubi links from Letterboxd and add tvhub play"
```

### Checkpoint 3 — Letterboxd film plays on the TV (controller + user)

- [ ] **C3.1** Pick a recent film currently on Tubi (`uv run tvhub jw offers <film>` shows a `tubitv` line; e.g. `aftersun`). Run `uv run tvhub play <letterboxd url> --dry-run`; it prints the Tubi content id.
- [ ] **C3.2** Run `uv run tvhub play <letterboxd url>`. User confirms the film starts playing on the TV.
- [ ] **C3.3** Run `uv run tvhub play <a film not on Tubi>`; it prints the "not streaming on your services" line and the TV is untouched.
- [ ] **C3.4 Record** in the ledger. **Gate:** C3.2 must pass.

---

## Iteration 4 — Persistence and sessions (Hub)

### Task 4.1: Schema, models and library queries

**Files:**
- Create: `src/tvhub/db.py`, `src/tvhub/library.py`
- Modify: `src/tvhub/models.py` (append)
- Test: `tests/test_db.py`, `tests/test_library.py`

**Interfaces:**
- Consumes: `FilmInfo`, `LogRequest`; `ServiceRule`, `RULES`.
- Produces: `db.connect(path: Path) -> sqlite3.Connection` (row_factory `sqlite3.Row`, foreign keys on, schema applied, parent dir created). New models `PlanKind = Literal["deep_link", "open"]`, `LinkSource = Literal["manual", "auto"]`, `ServiceState(id, name, channel_id: str | None, subscribed: bool, priority: int)`, `Link(service_id, content_id, media_type, source: LinkSource, verified: bool)`, `Plan(service_id, service_name, kind: PlanKind, channel_id: str, content_id: str | None, media_type: str | None, post_launch_key: str | None, link_source: LinkSource | None, verified: bool)`. Library functions (all take `conn: sqlite3.Connection` first; callers own transactions with `with conn:`):
  - `upsert_film(conn, info: FilmInfo, now: str) -> int` (stores `tmdb_id`; never touches `justwatch_id`)
  - `set_justwatch_id(conn, film_id: int, justwatch_id: str) -> None`
  - `get_film(conn, film_id: int) -> sqlite3.Row | None`
  - `get_film_by_slug(conn, slug: str) -> sqlite3.Row | None`
  - `sync_services(conn, rules: Sequence[ServiceRule], subscribed: Sequence[str]) -> None` (raises `ValueError` naming unknown ids)
  - `list_services(conn, subscribed_only: bool = False) -> list[ServiceState]` (ordered by priority, then id)
  - `get_service(conn, service_id: str) -> ServiceState | None`
  - `set_channel_id(conn, service_id: str, channel_id: str) -> None`
  - `upsert_auto_link(conn, film_id: int, service_id: str, content_id: str, media_type: str) -> None` (resets `verified_at` when `content_id` changes)
  - `list_links(conn, film_id: int) -> list[Link]`
  - `mark_verified(conn, film_id: int, service_id: str, source: str, now: str) -> None`
  - `create_session(conn, film_id: int, service_id: str, plan_kind: str, now: str) -> int` (status `playing`, launch_check `pending`)
  - `get_session(conn, session_id: int) -> sqlite3.Row | None` (session columns + `title`, `poster_url`, `letterboxd_slug`)
  - `latest_open_session(conn) -> sqlite3.Row | None` (same columns; newest `playing`)
  - `set_launch_check(conn, session_id: int, result: str) -> None`
  - `update_session_progress(conn, session_id: int, position_s: int | None, duration_s: int | None) -> None`
  - `close_session(conn, session_id: int, status: str, now: str, diary_entry_id: int | None = None) -> None`
  - `add_diary_entry(conn, film_id: int, req: LogRequest, origin: str, post_state: str) -> int`
  - `set_diary_post_state(conn, entry_id: int, state: str, now: str) -> None`
  - `pending_diary_entries(conn) -> list[tuple[int, str, LogRequest]]` ((entry id, film slug, request), oldest first)

- [ ] **Step 1: Write failing tests `tests/test_db.py` and `tests/test_library.py`**

```python
# tests/test_db.py
import sqlite3
from pathlib import Path

import pytest

from tvhub import db


def test_connect_creates_schema_and_parent_dir(tmp_path: Path) -> None:
    path = tmp_path / "sub" / "t.db"
    conn = db.connect(path)
    tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"film", "service", "content_link", "diary_entry", "play_session"} <= tables
    conn.close()
    db.connect(path).close()  # re-connecting to an existing database must not fail


def test_foreign_keys_enforced(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(
                "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)"
                " VALUES (999, 'nope', 'open', 'playing', '2026-01-01T00:00:00+00:00', 'pending')"
            )


def test_session_status_is_constrained(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    with conn:
        conn.execute("INSERT INTO service (id, name) VALUES ('tubi', 'Tubi')")
        conn.execute(
            "INSERT INTO film (letterboxd_slug, title, fetched_at) VALUES ('x', 'X', '2026-01-01T00:00:00+00:00')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        with conn:
            conn.execute(
                "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)"
                " VALUES (1, 'tubi', 'open', 'bogus', '2026-01-01T00:00:00+00:00', 'pending')"
            )
```

```python
# tests/test_library.py
from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.models import FilmInfo, Link, LogRequest
from tvhub.resolver import RULES

NOW = "2026-12-16T20:00:00+00:00"
LATER = "2026-12-16T21:00:00+00:00"
INFO = FilmInfo("the-thing", "The Thing", 1982, "https://p/230", 109, "John Carpenter", 1091)


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def test_upsert_film_is_idempotent_and_updates(conn) -> None:
    with conn:
        a = library.upsert_film(conn, INFO, NOW)
        library.set_justwatch_id(conn, a, "tm123")
        b = library.upsert_film(conn, FilmInfo("the-thing", "The Thing (1982)", 1982, None, 109, None, 1091), LATER)
    assert a == b
    row = library.get_film(conn, a)
    assert row["title"] == "The Thing (1982)"
    assert row["fetched_at"] == LATER
    assert (row["tmdb_id"], row["justwatch_id"]) == (1091, "tm123")  # re-fetch keeps the JustWatch match
    assert library.get_film_by_slug(conn, "the-thing")["id"] == a
    assert library.get_film_by_slug(conn, "nope") is None


def test_sync_services_subscription_and_priority(conn) -> None:
    tubi = library.get_service(conn, "tubi")
    assert (tubi.subscribed, tubi.priority, tubi.channel_id) == (True, 0, "41468")
    with conn:
        library.sync_services(conn, RULES, [])
    assert library.list_services(conn, subscribed_only=True) == []
    assert library.get_service(conn, "tubi").priority == 1000


def test_sync_services_rejects_unknown(conn) -> None:
    with pytest.raises(ValueError, match="netflix"):
        library.sync_services(conn, RULES, ["netflix"])


def test_auto_link_upsert_resets_verification_on_change(conn) -> None:
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        library.upsert_auto_link(conn, fid, "tubi", "1", "movie")
        library.mark_verified(conn, fid, "tubi", "auto", NOW)
        library.upsert_auto_link(conn, fid, "tubi", "1", "movie")
    assert library.list_links(conn, fid) == [Link("tubi", "1", "movie", "auto", True)]
    with conn:
        library.upsert_auto_link(conn, fid, "tubi", "2", "movie")
    assert library.list_links(conn, fid) == [Link("tubi", "2", "movie", "auto", False)]


def test_session_lifecycle(conn) -> None:
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        s1 = library.create_session(conn, fid, "tubi", "deep_link", NOW)
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
    latest = library.latest_open_session(conn)
    assert latest["id"] == s2 and latest["title"] == "The Thing" and latest["launch_check"] == "pending"
    with conn:
        library.set_launch_check(conn, s2, "ok")
        library.update_session_progress(conn, s2, 61, 6540)
        library.close_session(conn, s2, "unfinished", LATER)
    row = library.get_session(conn, s2)
    assert (row["status"], row["launch_check"], row["last_position_s"], row["duration_s"], row["ended_at"]) == (
        "unfinished", "ok", 61, 6540, LATER,
    )
    assert library.latest_open_session(conn)["id"] == s1
    assert library.get_session(conn, 999) is None


def test_diary_pending_roundtrip(conn) -> None:
    req = LogRequest(date(2026, 12, 16), rating=4.5, review="Wow", liked=True, tags=("horror", "remake"))
    with conn:
        fid = library.upsert_film(conn, INFO, NOW)
        e1 = library.add_diary_entry(conn, fid, req, origin="app", post_state="pending")
        e2 = library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 17)), origin="app", post_state="pending")
        library.set_diary_post_state(conn, e2, "posted", NOW)
    assert library.pending_diary_entries(conn) == [(e1, "the-thing", req)]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_db.py tests/test_library.py -v`
Expected: FAIL with `ImportError` for `tvhub.db` / `tvhub.library`.

- [ ] **Step 3: Append to `src/tvhub/models.py`** (and add `from typing import Literal` to its imports)

```python
PlanKind = Literal["deep_link", "open"]
LinkSource = Literal["manual", "auto"]


@dataclass(frozen=True)
class ServiceState:
    id: str  # tvhub service id, e.g. "tubi"
    name: str
    channel_id: str | None
    subscribed: bool
    priority: int


@dataclass(frozen=True)
class Link:
    service_id: str
    content_id: str
    media_type: str
    source: LinkSource
    verified: bool


@dataclass(frozen=True)
class Plan:
    service_id: str
    service_name: str
    kind: PlanKind
    channel_id: str
    content_id: str | None
    media_type: str | None
    post_launch_key: str | None
    link_source: LinkSource | None
    verified: bool
```

- [ ] **Step 4: Implement `src/tvhub/db.py`**

```python
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    letterboxd_slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER,
    justwatch_id TEXT,
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS service (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    roku_channel_id TEXT,
    subscribed INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL DEFAULT 1000
);
CREATE TABLE IF NOT EXISTS content_link (
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    content_id TEXT NOT NULL,
    media_type TEXT NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('auto', 'manual')),
    verified_at TEXT,
    PRIMARY KEY (film_id, service_id, source)
);
CREATE TABLE IF NOT EXISTS diary_entry (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review_text TEXT,
    tags TEXT,
    letterboxd_url TEXT UNIQUE,
    origin TEXT NOT NULL CHECK (origin IN ('app', 'letterboxd')),
    post_state TEXT NOT NULL CHECK (post_state IN ('posted', 'pending', 'failed')),
    synced_at TEXT
);
CREATE TABLE IF NOT EXISTS play_session (
    id INTEGER PRIMARY KEY,
    film_id INTEGER NOT NULL REFERENCES film(id),
    service_id TEXT NOT NULL REFERENCES service(id),
    plan TEXT NOT NULL CHECK (plan IN ('deep_link', 'search', 'open')),
    status TEXT NOT NULL CHECK (status IN ('playing', 'finished', 'unfinished', 'not_watched')),
    started_at TEXT NOT NULL,
    ended_at TEXT,
    last_position_s INTEGER,
    duration_s INTEGER,
    launch_check TEXT NOT NULL CHECK (launch_check IN ('pending', 'ok', 'failed')),
    diary_entry_id INTEGER REFERENCES diary_entry(id)
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn
```

- [ ] **Step 5: Implement `src/tvhub/library.py`**

```python
"""SQLite queries. No business rules; callers own transactions (`with conn:`)."""

import sqlite3
from collections.abc import Sequence
from datetime import date

from .models import FilmInfo, Link, LogRequest, ServiceState
from .resolver import ServiceRule

_SESSION_SELECT = (
    "SELECT s.*, f.title, f.poster_url, f.letterboxd_slug FROM play_session s JOIN film f ON f.id = s.film_id"
)


def upsert_film(conn: sqlite3.Connection, info: FilmInfo, now: str) -> int:
    conn.execute(
        """INSERT INTO film (letterboxd_slug, title, year, poster_url, runtime, director, tmdb_id, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(letterboxd_slug) DO UPDATE SET
             title = excluded.title, year = excluded.year, poster_url = excluded.poster_url,
             runtime = excluded.runtime, director = excluded.director, tmdb_id = excluded.tmdb_id,
             fetched_at = excluded.fetched_at""",
        (info.slug, info.title, info.year, info.poster_url, info.runtime, info.director, info.tmdb_id, now),
    )
    return conn.execute("SELECT id FROM film WHERE letterboxd_slug = ?", (info.slug,)).fetchone()["id"]


def get_film(conn: sqlite3.Connection, film_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE id = ?", (film_id,)).fetchone()


def get_film_by_slug(conn: sqlite3.Connection, slug: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM film WHERE letterboxd_slug = ?", (slug,)).fetchone()


def set_justwatch_id(conn: sqlite3.Connection, film_id: int, justwatch_id: str) -> None:
    conn.execute("UPDATE film SET justwatch_id = ? WHERE id = ?", (justwatch_id, film_id))


def sync_services(conn: sqlite3.Connection, rules: Sequence[ServiceRule], subscribed: Sequence[str]) -> None:
    known = {r.id for r in rules}
    unknown = [s for s in subscribed if s not in known]
    if unknown:
        raise ValueError(f"unknown service(s) in config: {', '.join(unknown)}; known: {', '.join(sorted(known))}")
    order = list(subscribed)
    for rule in rules:
        is_sub = rule.id in order
        conn.execute(
            """INSERT INTO service (id, name, roku_channel_id, subscribed, priority) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 name = excluded.name,
                 roku_channel_id = COALESCE(excluded.roku_channel_id, service.roku_channel_id),
                 subscribed = excluded.subscribed, priority = excluded.priority""",
            (rule.id, rule.name, rule.channel_id, int(is_sub), order.index(rule.id) if is_sub else 1000),
        )


def _service(row: sqlite3.Row) -> ServiceState:
    return ServiceState(
        id=row["id"], name=row["name"], channel_id=row["roku_channel_id"],
        subscribed=bool(row["subscribed"]), priority=row["priority"],
    )


def list_services(conn: sqlite3.Connection, subscribed_only: bool = False) -> list[ServiceState]:
    where = "WHERE subscribed = 1" if subscribed_only else ""
    return [_service(r) for r in conn.execute(f"SELECT * FROM service {where} ORDER BY priority, id")]


def get_service(conn: sqlite3.Connection, service_id: str) -> ServiceState | None:
    row = conn.execute("SELECT * FROM service WHERE id = ?", (service_id,)).fetchone()
    return _service(row) if row else None


def set_channel_id(conn: sqlite3.Connection, service_id: str, channel_id: str) -> None:
    conn.execute("UPDATE service SET roku_channel_id = ? WHERE id = ?", (channel_id, service_id))


def upsert_auto_link(
    conn: sqlite3.Connection, film_id: int, service_id: str, content_id: str, media_type: str
) -> None:
    conn.execute(
        """INSERT INTO content_link (film_id, service_id, content_id, media_type, source, verified_at)
           VALUES (?, ?, ?, ?, 'auto', NULL)
           ON CONFLICT(film_id, service_id, source) DO UPDATE SET
             verified_at = CASE WHEN content_link.content_id = excluded.content_id
                                THEN content_link.verified_at ELSE NULL END,
             content_id = excluded.content_id, media_type = excluded.media_type""",
        (film_id, service_id, content_id, media_type),
    )


def list_links(conn: sqlite3.Connection, film_id: int) -> list[Link]:
    return [
        Link(r["service_id"], r["content_id"], r["media_type"], r["source"], r["verified_at"] is not None)
        for r in conn.execute(
            "SELECT * FROM content_link WHERE film_id = ? ORDER BY service_id, source", (film_id,)
        )
    ]


def mark_verified(conn: sqlite3.Connection, film_id: int, service_id: str, source: str, now: str) -> None:
    conn.execute(
        "UPDATE content_link SET verified_at = ? WHERE film_id = ? AND service_id = ? AND source = ?",
        (now, film_id, service_id, source),
    )


def create_session(conn: sqlite3.Connection, film_id: int, service_id: str, plan_kind: str, now: str) -> int:
    cur = conn.execute(
        """INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check)
           VALUES (?, ?, ?, 'playing', ?, 'pending')""",
        (film_id, service_id, plan_kind, now),
    )
    return cur.lastrowid


def get_session(conn: sqlite3.Connection, session_id: int) -> sqlite3.Row | None:
    return conn.execute(f"{_SESSION_SELECT} WHERE s.id = ?", (session_id,)).fetchone()


def latest_open_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        f"{_SESSION_SELECT} WHERE s.status = 'playing' ORDER BY s.started_at DESC, s.id DESC LIMIT 1"
    ).fetchone()


def set_launch_check(conn: sqlite3.Connection, session_id: int, result: str) -> None:
    conn.execute("UPDATE play_session SET launch_check = ? WHERE id = ?", (result, session_id))


def update_session_progress(
    conn: sqlite3.Connection, session_id: int, position_s: int | None, duration_s: int | None
) -> None:
    conn.execute(
        "UPDATE play_session SET last_position_s = ?, duration_s = ? WHERE id = ?",
        (position_s, duration_s, session_id),
    )


def close_session(
    conn: sqlite3.Connection, session_id: int, status: str, now: str, diary_entry_id: int | None = None
) -> None:
    conn.execute(
        "UPDATE play_session SET status = ?, ended_at = ?, diary_entry_id = ? WHERE id = ?",
        (status, now, diary_entry_id, session_id),
    )


def add_diary_entry(
    conn: sqlite3.Connection, film_id: int, req: LogRequest, origin: str, post_state: str
) -> int:
    cur = conn.execute(
        """INSERT INTO diary_entry (film_id, watched_date, rating, liked, rewatch, review_text, tags, origin, post_state)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            film_id, req.watched_date.isoformat(), req.rating, int(req.liked), int(req.rewatch),
            req.review, ",".join(req.tags) or None, origin, post_state,
        ),
    )
    return cur.lastrowid


def set_diary_post_state(conn: sqlite3.Connection, entry_id: int, state: str, now: str) -> None:
    conn.execute("UPDATE diary_entry SET post_state = ?, synced_at = ? WHERE id = ?", (state, now, entry_id))


def pending_diary_entries(conn: sqlite3.Connection) -> list[tuple[int, str, LogRequest]]:
    rows = conn.execute(
        """SELECT d.*, f.letterboxd_slug FROM diary_entry d JOIN film f ON f.id = d.film_id
           WHERE d.post_state = 'pending' ORDER BY d.id"""
    )
    return [
        (
            r["id"],
            r["letterboxd_slug"],
            LogRequest(
                watched_date=date.fromisoformat(r["watched_date"]),
                rating=r["rating"],
                review=r["review_text"],
                liked=bool(r["liked"]),
                rewatch=bool(r["rewatch"]),
                tags=tuple(r["tags"].split(",")) if r["tags"] else (),
            ),
        )
        for r in rows
    ]
```

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest tests/test_db.py tests/test_library.py -v`
Expected: 9 passed.

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/models.py src/tvhub/db.py src/tvhub/library.py tests/test_db.py tests/test_library.py
git commit -m "feat: add SQLite schema and library queries"
```

---

### Task 4.2: Play plans in the resolver

**Files:**
- Modify: `src/tvhub/resolver.py` (append functions; extend the models import)
- Test: `tests/test_resolver.py` (append)

**Interfaces:**
- Consumes: `Link`, `Plan`, `PlanKind`, `ServiceState`.
- Produces: `best_link(links: list[Link], service_id: str) -> Link | None`; `build_plans(services: list[ServiceState], links: list[Link], offered: set[str]) -> list[Plan]`; `plan_for(service: ServiceState, links: list[Link], kind: PlanKind) -> Plan` (raises `ValueError` when `kind == "deep_link"` and no link exists).

Ordering rule (spec §4): only subscribed services with a known channel id. Deep-link plans first, sorted by link tier (manual = 0, verified auto = 1, unverified auto = 2) and then service priority. Then open-channel plans, by priority, for services that offer the film but have no link. Open plans have no post-launch key (a blind keypress on an app home screen can activate a random tile). Cross-service ordering gets its tests in Iteration 7, when a second service exists.

- [ ] **Step 1: Append failing tests to `tests/test_resolver.py`** (add `import pytest` and extend the imports: `from tvhub.models import Link, ServiceState, StreamOffer` and `from tvhub.resolver import RULES, best_link, build_plans, links_from_offers, offered_services, plan_for, rule_for`)

```python
def svc(id: str, priority: int = 0, channel: str | None = "41468", subscribed: bool = True) -> ServiceState:
    return ServiceState(id=id, name=rule_for(id).name, channel_id=channel, subscribed=subscribed, priority=priority)


def test_best_link_prefers_manual_then_verified() -> None:
    auto = Link("tubi", "1", "movie", "auto", False)
    verified = Link("tubi", "2", "movie", "auto", True)
    manual = Link("tubi", "3", "movie", "manual", False)
    assert best_link([auto], "tubi") is auto
    assert best_link([auto, verified], "tubi") is verified
    assert best_link([verified, manual], "tubi") is manual
    assert best_link([auto], "prime") is None


def test_build_plans_deep_link() -> None:
    plans = build_plans([svc("tubi")], [Link("tubi", "675222", "movie", "auto", True)], offered={"tubi"})
    assert len(plans) == 1
    p = plans[0]
    assert (p.service_id, p.service_name, p.kind, p.channel_id) == ("tubi", "Tubi", "deep_link", "41468")
    assert (p.content_id, p.media_type, p.link_source, p.verified) == ("675222", "movie", "auto", True)
    assert p.post_launch_key == rule_for("tubi").post_launch_key


def test_build_plans_open_when_offered_without_link() -> None:
    plans = build_plans([svc("tubi")], [], offered={"tubi"})
    assert [(p.kind, p.content_id, p.post_launch_key) for p in plans] == [("open", None, None)]


def test_build_plans_skips_unsubscribed_unknown_channel_and_unoffered() -> None:
    link = [Link("tubi", "1", "movie", "auto", False)]
    assert build_plans([svc("tubi", subscribed=False)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi", channel=None)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi")], [], offered=set()) == []


def test_plan_for() -> None:
    tubi = svc("tubi")
    link = Link("tubi", "675222", "movie", "auto", False)
    assert plan_for(tubi, [link], "deep_link").content_id == "675222"
    assert plan_for(tubi, [], "open").kind == "open"
    with pytest.raises(ValueError):
        plan_for(tubi, [], "deep_link")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_resolver.py -v`
Expected: FAIL with `ImportError: cannot import name 'best_link'`.

- [ ] **Step 3: Append to `src/tvhub/resolver.py`** (change the import to `from .models import Link, Plan, PlanKind, ServiceState, StreamOffer`)

```python
def _tier(link: Link) -> int:
    if link.source == "manual":
        return 0
    return 1 if link.verified else 2


def best_link(links: list[Link], service_id: str) -> Link | None:
    return min((l for l in links if l.service_id == service_id), key=_tier, default=None)


def _plan(service: ServiceState, link: Link | None) -> Plan:
    if service.channel_id is None:
        raise ValueError(f"service {service.id} has no Roku channel id")
    if link is None:
        return Plan(
            service_id=service.id, service_name=service.name, kind="open", channel_id=service.channel_id,
            content_id=None, media_type=None, post_launch_key=None, link_source=None, verified=False,
        )
    return Plan(
        service_id=service.id, service_name=service.name, kind="deep_link", channel_id=service.channel_id,
        content_id=link.content_id, media_type=link.media_type,
        post_launch_key=rule_for(service.id).post_launch_key, link_source=link.source, verified=link.verified,
    )


def build_plans(services: list[ServiceState], links: list[Link], offered: set[str]) -> list[Plan]:
    playable = sorted((s for s in services if s.subscribed and s.channel_id is not None), key=lambda s: s.priority)
    deep: list[tuple[int, int, Plan]] = []
    open_plans: list[Plan] = []
    for service in playable:
        link = best_link(links, service.id)
        if link is not None:
            deep.append((_tier(link), service.priority, _plan(service, link)))
        elif service.id in offered:
            open_plans.append(_plan(service, None))
    deep.sort(key=lambda t: (t[0], t[1]))
    return [p for _, _, p in deep] + open_plans


def plan_for(service: ServiceState, links: list[Link], kind: PlanKind) -> Plan:
    if kind == "open":
        return _plan(service, None)
    link = best_link(links, service.id)
    if link is None:
        raise ValueError(f"no content link for {service.id}")
    return _plan(service, link)
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_resolver.py -v`
Expected: 9 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/resolver.py tests/test_resolver.py
git commit -m "feat: add play-plan building to the resolver"
```

---

### Task 4.3: Hub orchestration

**Files:**
- Create: `src/tvhub/core.py`, `tests/stub_justwatch.py`
- Test: `tests/test_core.py`

**Interfaces:**
- Consumes: everything from Tasks 1.1–4.2.
- Produces: `Hub(db_path: Path, letterboxd: Letterboxd, justwatch: JustWatch, roku: Callable[[], Roku], subscribed: Sequence[str], *, now: Callable[[], str] = utcnow, sleep: Callable[[float], None] = time.sleep)` with methods (`film_detail` looks the film up on JustWatch once, stores the JustWatch id on the film row, and fetches offers on every call). Test helper `tests/stub_justwatch.py`: `OFFERS` (list of `StreamOffer`: tubitv 675222, amazonprimevideo GTI, crave 61743, netflix) and `StubJustWatch(offers=OFFERS, jw_id="tm1")` with `find_id`, `offers`, and call logs `find_calls`, `offer_calls`.
  - `startup() -> None` — sync services, retry pending diary posts; `LbdError` is logged with `logging.warning`, not raised.
  - `film_detail(ref: str) -> dict` → `{"film": {...film row...}, "plans": [Plan as dict], "offers": [StreamOffer as dict]}`; raises `ValueError` for a bad ref.
  - `play(film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]`
  - `verify_launch(session_id: int, plan: Plan) -> bool`
  - `session(session_id: int) -> dict`
  - `prompt() -> dict | None`
  - `log(session_id: int, req: LogRequest) -> dict` → `{"diary_entry_id": int, "post_state": "posted" | "pending", "error": str | None}`
  - `close(session_id: int, status: Literal["unfinished", "not_watched"]) -> dict`
  - `retry_pending() -> int`
  - `tv_status() -> str` (`"connected" | "unreachable" | "control_disabled"`)
  - Errors `NotFound(Exception)`, `Conflict(Exception)`; constants `VERIFY_DELAY_S = 8.0`, `POST_LAUNCH_WAIT_S = 2.0`, `FILM_CACHE_TTL = timedelta(days=7)`, `PLAYING_STATES = {"play", "pause", "buffer"}`; `utcnow() -> str`.

- [ ] **Step 0: Create the JustWatch stub `tests/stub_justwatch.py`**

```python
"""Stand-in for tvhub.justwatch.JustWatch in Hub/API tests."""

from tvhub.models import StreamOffer

OFFERS = [
    StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222"),
    StreamOffer(
        "amazonprimevideo", "Amazon Prime Video",
        "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
    ),
    StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743"),
    StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701"),
]


class StubJustWatch:
    def __init__(self, offers: list[StreamOffer] = OFFERS, jw_id: str | None = "tm1") -> None:
        self.offer_list = list(offers)
        self.jw_id = jw_id
        self.find_calls: list[tuple[str, int | None, int | None]] = []
        self.offer_calls: list[str] = []

    def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> str | None:
        self.find_calls.append((title, year, tmdb_id))
        return self.jw_id

    def offers(self, jw_id: str) -> list[StreamOffer]:
        self.offer_calls.append(jw_id)
        return list(self.offer_list)
```

- [ ] **Step 1: Write failing tests `tests/test_core.py`**

```python
from datetime import date
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from tvhub.core import POST_LAUNCH_WAIT_S, VERIFY_DELAY_S, Conflict, Hub, NotFound
from tvhub.letterboxd import Letterboxd, LbdError
from tvhub.models import LogRequest
from tvhub.resolver import rule_for
from tvhub.roku import Roku

FIXTURES = Path(__file__).parent / "fixtures"
FILM_JSON = (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")
PAGE_HTML = '<body class="film" data-tmdb-id="10331" data-tmdb-type="movie">'
SLUG = "night-of-the-living-dead"


class Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.fail_log = False

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[0] == "film":
            return FILM_JSON
        if args[0] == "web":
            return PAGE_HTML
        if args[0] == "log":
            if self.fail_log:
                raise LbdError("log", "session expired")
            return ""
        raise AssertionError(args)


@pytest.fixture
def env(tmp_path: Path):
    fake = FakeRoku()
    runner = Runner()
    sleeps: list[float] = []
    hub = Hub(
        tmp_path / "t.db",
        Letterboxd(runner),
        StubJustWatch(),
        lambda: Roku("10.0.0.5", transport=fake.transport),
        ["tubi"],
        now=lambda: "2026-12-16T20:00:00+00:00",
        sleep=sleeps.append,
    )
    hub.startup()
    return hub, fake, runner, sleeps


def film_id(hub: Hub) -> int:
    return hub.film_detail(SLUG)["film"]["id"]


def test_film_detail_returns_tubi_plan(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(f"https://letterboxd.com/film/{SLUG}/")
    assert detail["film"]["title"] == "Night of the Living Dead"
    assert [(p["service_id"], p["kind"], p["content_id"]) for p in detail["plans"]] == [
        ("tubi", "deep_link", "675222")
    ]
    assert len(detail["offers"]) == 4
    assert (detail["film"]["tmdb_id"], detail["film"]["justwatch_id"]) == (10331, "tm1")


def test_film_detail_uses_cache_and_stored_justwatch_id(env) -> None:
    hub, _, runner, _ = env
    hub.film_detail(SLUG)
    hub.film_detail(SLUG)
    assert [c[0] for c in runner.calls] == ["film", "web"]
    assert hub.justwatch.find_calls == [("Night of the Living Dead", 1968, 10331)]
    assert hub.justwatch.offer_calls == ["tm1", "tm1"]


def test_film_not_on_justwatch_has_no_plans(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(jw_id=None),
              lambda: Roku("x", transport=fake.transport), ["tubi"], sleep=lambda s: None)
    hub.startup()
    detail = hub.film_detail(SLUG)
    assert (detail["plans"], detail["offers"], detail["film"]["justwatch_id"]) == ([], [], None)
    assert hub.justwatch.offer_calls == []


def test_film_detail_rejects_bad_ref(env) -> None:
    hub, *_ = env
    with pytest.raises(ValueError):
        hub.film_detail("The Thing")


def test_play_deep_link_launches_and_creates_session(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.calls.clear()
    session_id, plan = hub.play(fid, "tubi", "deep_link")
    key = rule_for("tubi").post_launch_key
    expected = [("POST", "/launch/41468?contentId=675222&mediaType=movie")]
    if key:
        expected.append(("POST", f"/keypress/{key}"))
    assert fake.calls == expected
    assert sleeps == ([POST_LAUNCH_WAIT_S] if key else [])
    s = hub.session(session_id)
    assert (s["status"], s["launch_check"], s["plan"], s["film_id"]) == ("playing", "pending", "deep_link", fid)


def test_play_open_has_no_keypress(env) -> None:
    hub, fake, *_ = env
    fid = film_id(hub)
    fake.calls.clear()
    hub.play(fid, "tubi", "open")
    assert fake.calls == [("POST", "/launch/41468")]


def test_play_rejects_unknown_film_and_unplayable_service(env) -> None:
    hub, *_ = env
    with pytest.raises(NotFound):
        hub.play(999, "tubi", "open")
    with pytest.raises(Conflict):
        hub.play(film_id(hub), "netflix", "open")


def test_verify_launch_success_records_progress_and_verifies_link(env) -> None:
    hub, fake, _, sleeps = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.state, fake.position_ms, fake.duration_ms = "play", 5_000, 5_760_000
    assert hub.verify_launch(session_id, plan) is True
    assert sleeps[-1] == VERIFY_DELAY_S
    s = hub.session(session_id)
    assert (s["launch_check"], s["last_position_s"], s["duration_s"]) == ("ok", 5, 5760)
    assert hub.film_detail(SLUG)["plans"][0]["verified"] is True


def test_verify_launch_failure_when_tv_left_the_app(env) -> None:
    hub, fake, *_ = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.active = None
    assert hub.verify_launch(session_id, plan) is False
    assert hub.session(session_id)["launch_check"] == "failed"


def test_verify_launch_failure_when_tv_unreachable(env) -> None:
    hub, fake, *_ = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.down = True
    assert hub.verify_launch(session_id, plan) is False
    assert hub.session(session_id)["launch_check"] == "failed"


def test_prompt_and_close(env) -> None:
    hub, *_ = env
    assert hub.prompt() is None
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    assert hub.prompt()["id"] == session_id
    assert hub.close(session_id, "unfinished")["status"] == "unfinished"
    assert hub.prompt() is None
    with pytest.raises(Conflict):
        hub.close(session_id, "not_watched")
    with pytest.raises(NotFound):
        hub.close(999, "not_watched")


def test_log_posts_and_finishes_session(env) -> None:
    hub, _, runner, _ = env
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    result = hub.log(session_id, LogRequest(date(2026, 12, 16), rating=4.0, liked=True))
    assert result["post_state"] == "posted" and result["error"] is None
    assert runner.calls[-1][:2] == ["log", f"https://letterboxd.com/film/{SLUG}/"]
    assert "--dry-run" not in runner.calls[-1]
    s = hub.session(session_id)
    assert (s["status"], s["diary_entry_id"]) == ("finished", result["diary_entry_id"])
    with pytest.raises(Conflict):
        hub.log(session_id, LogRequest(date(2026, 12, 16)))


def test_log_failure_keeps_entry_pending_then_retry_posts(env) -> None:
    hub, _, runner, _ = env
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    runner.fail_log = True
    result = hub.log(session_id, LogRequest(date(2026, 12, 16), rating=3.5))
    assert result["post_state"] == "pending"
    assert "session expired" in result["error"]
    assert hub.session(session_id)["status"] == "finished"
    with pytest.raises(LbdError):
        hub.retry_pending()
    runner.fail_log = False
    assert hub.retry_pending() == 1
    assert hub.retry_pending() == 0


def test_startup_does_not_raise_when_pending_post_fails(tmp_path: Path) -> None:
    runner = Runner()
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"], sleep=lambda s: None)
    hub.startup()
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    runner.fail_log = True
    hub.log(session_id, LogRequest(date(2026, 12, 16)))
    hub.startup()  # must log a warning, not raise


def test_tv_status(env) -> None:
    hub, fake, *_ = env
    assert hub.tv_status() == "connected"
    fake.down = True
    assert hub.tv_status() == "unreachable"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_core.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tvhub.core'`.

- [ ] **Step 3: Implement `src/tvhub/core.py`**

```python
"""Orchestration: the only module that combines Letterboxd, Roku and the database."""

import logging
import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from . import db, library
from .justwatch import JustWatch
from .letterboxd import Letterboxd, LbdError, slug_from_ref
from .models import LogRequest, Plan, PlanKind
from .resolver import RULES, build_plans, links_from_offers, offered_services, plan_for
from .roku import Roku, RokuControlDisabled, RokuError

log = logging.getLogger(__name__)

VERIFY_DELAY_S = 8.0
POST_LAUNCH_WAIT_S = 2.0
FILM_CACHE_TTL = timedelta(days=7)
PLAYING_STATES = {"play", "pause", "buffer"}


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Hub:
    def __init__(
        self,
        db_path: Path,
        letterboxd: Letterboxd,
        justwatch: JustWatch,
        roku: Callable[[], Roku],
        subscribed: Sequence[str],
        *,
        now: Callable[[], str] = utcnow,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.db_path = db_path
        self.letterboxd = letterboxd
        self.justwatch = justwatch
        self.roku = roku
        self.subscribed = tuple(subscribed)
        self.now = now
        self.sleep = sleep

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        conn = db.connect(self.db_path)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    # --- startup -------------------------------------------------------------

    def startup(self) -> None:
        with self._db() as conn:
            library.sync_services(conn, RULES, self.subscribed)
        try:
            posted = self.retry_pending()
            if posted:
                log.info("posted %d pending diary entries", posted)
        except LbdError as e:
            log.warning("pending diary entries not posted: %s", e)

    # --- films and plans -----------------------------------------------------

    def _is_stale(self, fetched_at: str) -> bool:
        return datetime.fromisoformat(self.now()) - datetime.fromisoformat(fetched_at) > FILM_CACHE_TTL

    def film_detail(self, ref: str) -> dict:
        slug = slug_from_ref(ref)
        with self._db() as conn:
            row = library.get_film_by_slug(conn, slug)
        if row is None or self._is_stale(row["fetched_at"]):
            info = self.letterboxd.film(slug)
            with self._db() as conn:
                film_id = library.upsert_film(conn, info, self.now())
        else:
            film_id = row["id"]
        with self._db() as conn:
            film = dict(library.get_film(conn, film_id))
        if film["justwatch_id"] is None:
            jw_id = self.justwatch.find_id(film["title"], film["year"], film["tmdb_id"])
            if jw_id is not None:
                with self._db() as conn:
                    library.set_justwatch_id(conn, film_id, jw_id)
                film["justwatch_id"] = jw_id
        offers = self.justwatch.offers(film["justwatch_id"]) if film["justwatch_id"] else []
        with self._db() as conn:
            for service_id, (content_id, media_type) in links_from_offers(offers).items():
                library.upsert_auto_link(conn, film_id, service_id, content_id, media_type)
            plans = build_plans(
                library.list_services(conn, subscribed_only=True),
                library.list_links(conn, film_id),
                offered_services(offers),
            )
        return {"film": film, "plans": [asdict(p) for p in plans], "offers": [asdict(o) for o in offers]}

    # --- playback ------------------------------------------------------------

    def play(self, film_id: int, service_id: str, kind: PlanKind) -> tuple[int, Plan]:
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            service = library.get_service(conn, service_id)
            if service is None or not service.subscribed or service.channel_id is None:
                raise Conflict(f"service {service_id!r} is not subscribed or has no Roku channel")
            try:
                plan = plan_for(service, library.list_links(conn, film_id), kind)
            except ValueError as e:
                raise Conflict(str(e)) from e
        roku = self.roku()
        params = None
        if plan.kind == "deep_link":
            params = {"contentId": plan.content_id or "", "mediaType": plan.media_type or "movie"}
        roku.launch(plan.channel_id, params)
        if plan.post_launch_key:
            self.sleep(POST_LAUNCH_WAIT_S)
            roku.keypress(plan.post_launch_key)
        with self._db() as conn:
            session_id = library.create_session(conn, film_id, service_id, plan.kind, self.now())
        return session_id, plan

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
        with self._db() as conn:
            library.set_launch_check(conn, session_id, "ok" if ok else "failed")
            if ok and media is not None:
                library.update_session_progress(conn, session_id, media.position_s, media.duration_s)
                if plan.kind == "deep_link" and plan.link_source is not None:
                    session = library.get_session(conn, session_id)
                    library.mark_verified(conn, session["film_id"], plan.service_id, plan.link_source, self.now())
        return ok

    # --- sessions ------------------------------------------------------------

    def session(self, session_id: int) -> dict:
        with self._db() as conn:
            row = library.get_session(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        return dict(row)

    def prompt(self) -> dict | None:
        with self._db() as conn:
            row = library.latest_open_session(conn)
        return dict(row) if row else None

    def _open_session(self, conn: sqlite3.Connection, session_id: int) -> sqlite3.Row:
        row = library.get_session(conn, session_id)
        if row is None:
            raise NotFound(f"session {session_id}")
        if row["status"] != "playing":
            raise Conflict(f"session {session_id} is already {row['status']}")
        return row

    def close(self, session_id: int, status: Literal["unfinished", "not_watched"]) -> dict:
        with self._db() as conn:
            self._open_session(conn, session_id)
            library.close_session(conn, session_id, status, self.now())
        return self.session(session_id)

    def log(self, session_id: int, req: LogRequest) -> dict:
        with self._db() as conn:
            session = self._open_session(conn, session_id)
            entry_id = library.add_diary_entry(conn, session["film_id"], req, origin="app", post_state="pending")
            library.close_session(conn, session_id, "finished", self.now(), entry_id)
        try:
            self.letterboxd.log(session["letterboxd_slug"], req)
        except LbdError as e:
            log.warning("diary entry %d kept pending: %s", entry_id, e)
            return {"diary_entry_id": entry_id, "post_state": "pending", "error": str(e)}
        with self._db() as conn:
            library.set_diary_post_state(conn, entry_id, "posted", self.now())
        return {"diary_entry_id": entry_id, "post_state": "posted", "error": None}

    def retry_pending(self) -> int:
        with self._db() as conn:
            pending = library.pending_diary_entries(conn)
        for entry_id, slug, req in pending:
            self.letterboxd.log(slug, req)
            with self._db() as conn:
                library.set_diary_post_state(conn, entry_id, "posted", self.now())
        return len(pending)

    # --- status --------------------------------------------------------------

    def tv_status(self) -> str:
        try:
            self.roku().device_info()
        except RokuControlDisabled:
            return "control_disabled"
        except RokuError:
            return "unreachable"
        return "connected"
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_core.py -v`
Expected: 15 passed.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/core.py tests/test_core.py tests/stub_justwatch.py
git commit -m "feat: add Hub orchestration for lookup, play, verify and log"
```

---

### Task 4.4: CLI on top of the Hub

**Files:**
- Modify: `src/tvhub/cli/common.py` (append `make_hub`), `src/tvhub/cli/play.py` (replace)

**Interfaces:**
- Consumes: `Hub`, `NotFound`, `Conflict`.
- Produces: `cli.common.make_hub(config: Config) -> Hub` (calls nothing; caller runs `startup()`); `EXPECTED_ERRORS` extended with `NotFound`, `Conflict`; commands `tvhub play <ref> [--service ID] [--open]` (plays the first plan, or the plan for `--service`; waits for verification and prints the session id and result), `tvhub prompt`, `tvhub log <session_id> [--date] [--rating] [--review] [--tags] [--like] [--rewatch]` (always posts: the Hub never dry-runs), `tvhub close <session_id> unfinished|not_watched`.

- [ ] **Step 1: Update `src/tvhub/cli/common.py`**

Add imports `from ..core import Conflict, Hub, NotFound`, change `EXPECTED_ERRORS` to `(RokuError, LbdError, JustWatchError, ValueError, NotFound, Conflict)`, and append:

```python
def make_hub(config: Config) -> Hub:
    return Hub(
        config.db_path, make_letterboxd(config), make_justwatch(config), lambda: make_roku(config), config.services
    )
```

- [ ] **Step 2: Replace `src/tvhub/cli/play.py`**

```python
"""`tvhub play|prompt|log|close`: the play-to-log flow through the Hub."""

import argparse
from datetime import date

from ..config import Config
from ..models import LogRequest
from .common import make_hub


def register(sub: argparse._SubParsersAction) -> None:
    play = sub.add_parser("play", help="start a Letterboxd film on the TV")
    play.add_argument("ref", help="Letterboxd film URL or slug")
    play.add_argument("--service", help="use this service's plan (default: first plan)")
    play.add_argument("--open", action="store_true", help="only open the channel, no deep link")
    play.set_defaults(func=_play)

    sub.add_parser("prompt", help="show the most recent unanswered play session").set_defaults(func=_prompt)

    log = sub.add_parser("log", help="log a play session to Letterboxd (posts for real)")
    log.add_argument("session_id", type=int)
    log.add_argument("--date", type=date.fromisoformat, default=date.today())
    log.add_argument("--rating", type=float)
    log.add_argument("--review")
    log.add_argument("--tags", default="")
    log.add_argument("--like", action="store_true")
    log.add_argument("--rewatch", action="store_true")
    log.set_defaults(func=_log)

    close = sub.add_parser("close", help="answer a play session without logging")
    close.add_argument("session_id", type=int)
    close.add_argument("status", choices=["unfinished", "not_watched"])
    close.set_defaults(func=_close)


def _play(config: Config, args: argparse.Namespace) -> None:
    hub = make_hub(config)
    hub.startup()
    detail = hub.film_detail(args.ref)
    film = detail["film"]
    print(f"{film['title']} ({film['year']})")
    plans = [p for p in detail["plans"] if args.service in (None, p["service_id"])]
    if not plans:
        names = sorted({o["service_name"] for o in detail["offers"]})
        print("not streaming on your services; streaming on: " + (", ".join(names) or "nothing"))
        return
    plan = plans[0]
    kind = "open" if args.open else plan["kind"]
    session_id, used = hub.play(film["id"], plan["service_id"], kind)
    print(f"session {session_id}: {used.kind} on {used.service_name} (contentId={used.content_id}); verifying…")
    ok = hub.verify_launch(session_id, used)
    print("playing ✓" if ok else "did not start (launch_check=failed)")


def _prompt(config: Config, args: argparse.Namespace) -> None:
    session = make_hub(config).prompt()
    if session is None:
        print("no open session")
        return
    print(f"session {session['id']}: {session['title']} started {session['started_at']} "
          f"(launch_check={session['launch_check']}, position={session['last_position_s']}/{session['duration_s']})")


def _log(config: Config, args: argparse.Namespace) -> None:
    hub = make_hub(config)
    hub.startup()
    req = LogRequest(
        watched_date=args.date,
        rating=args.rating,
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=tuple(t.strip() for t in args.tags.split(",") if t.strip()),
    )
    result = hub.log(args.session_id, req)
    print(f"diary entry {result['diary_entry_id']}: {result['post_state']}"
          + (f" ({result['error']})" if result["error"] else ""))


def _close(config: Config, args: argparse.Namespace) -> None:
    session = make_hub(config).close(args.session_id, args.status)
    print(f"session {session['id']}: {session['status']}")
```

- [ ] **Step 3: Check**

Run: `uv run tvhub --help` — Expected: `probe`, `lb`, `play`, `prompt`, `log`, `close`.
Run: `uv run tvhub --config nope.toml prompt` — Expected: `no open session` (creates `data/tvhub.db`).
Run: `uv run pytest -v` — Expected: all pass.

- [ ] **Step 4: Commit**

```bash
git add src/tvhub/cli
git commit -m "feat: route tvhub play/prompt/log/close through the Hub"
```

### Checkpoint 4 — sessions against the real TV and Letterboxd (controller + user)

- [ ] **C4.1** `uv run tvhub play <letterboxd url of a Tubi film>` → the film plays; output ends with `playing ✓`.
- [ ] **C4.2** `uv run tvhub prompt` shows that session with `launch_check=ok`.
- [ ] **C4.3** `uv run tvhub play <same film>` again → the plan is now marked verified (visible as `deep_link` with the same contentId); `uv run tvhub close <id> not_watched` answers it.
- [ ] **C4.4** Switch the TV to Home with the remote, then `uv run tvhub play <film> --open` and press Home on the remote within 5 s → output ends with `did not start`.
- [ ] **C4.5** With the user's chosen film, rating and review: `uv run tvhub log <session id> --rating …`. Output `posted`; user confirms the entry on letterboxd.com.
- [ ] **C4.6 Record** in the ledger. **Gate:** C4.1, C4.2 and C4.5 must pass.

---

## Iteration 5 — HTTP API

### Task 5.1: FastAPI app and `tvhub serve`

**Files:**
- Create: `src/tvhub/api.py`, `src/tvhub/cli/serve.py`
- Modify: `src/tvhub/cli/__init__.py`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Hub`, `NotFound`, `Conflict`; `RokuError`, `RokuUnreachable`, `RokuControlDisabled`; `LbdError`, `LbdMissing`; `LogRequest`; `make_hub`.
- Produces: `create_app(hub: Hub, static_dir: Path | None = None) -> FastAPI`; command `tvhub serve` (runs `hub.startup()`, then uvicorn on `config.host:config.port`, serving `frontend/dist` if it exists).

Routes (all JSON; error format and codes from Global Constraints):

| Method | Path | Body | Response |
|---|---|---|---|
| GET | `/api/health` | — | `{"tv": "connected" \| "unreachable" \| "control_disabled"}` |
| GET | `/api/films?ref=<url or slug>` | — | `Hub.film_detail` result |
| POST | `/api/films/{film_id}/play` | `{"service_id": str, "kind": "deep_link" \| "open"}` | `{"session_id": int, "plan": Plan}`; schedules `verify_launch` as a background task |
| GET | `/api/sessions/{id}` | — | session dict |
| GET | `/api/prompt` | — | session dict or `null` |
| POST | `/api/sessions/{id}/log` | `{"watched_date": "YYYY-MM-DD", "rating": 0.5..5 step 0.5 \| null, "review": str \| null, "liked": bool, "rewatch": bool, "tags": [str]}` | `Hub.log` result |
| POST | `/api/sessions/{id}/close` | `{"status": "unfinished" \| "not_watched"}` | session dict |

- [ ] **Step 1: Write failing tests `tests/test_api.py`**

```python
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.justwatch import JustWatchError
from tvhub.letterboxd import Letterboxd, LbdMissing
from tvhub.roku import Roku

FIXTURES = Path(__file__).parent / "fixtures"
SLUG = "night-of-the-living-dead"


def runner(args: list[str]) -> str:
    if args[0] == "film":
        return (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")
    if args[0] == "web":
        return '<body data-tmdb-id="10331">'
    return ""


@pytest.fixture
def setup(tmp_path: Path):
    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], sleep=lambda s: None,
    )
    hub.startup()
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "index.html").write_text("<h1>tvhub</h1>", encoding="utf-8")
    return TestClient(create_app(hub, tmp_path / "ui")), fake


def film_id(client: TestClient) -> int:
    return client.get("/api/films", params={"ref": SLUG}).json()["film"]["id"]


def test_health(setup) -> None:
    client, fake = setup
    assert client.get("/api/health").json() == {"tv": "connected"}
    fake.down = True
    assert client.get("/api/health").json() == {"tv": "unreachable"}


def test_film_lookup_and_bad_ref(setup) -> None:
    client, _ = setup
    body = client.get("/api/films", params={"ref": SLUG}).json()
    assert body["plans"][0]["service_id"] == "tubi"
    r = client.get("/api/films", params={"ref": "The Thing"})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_play_runs_verification_then_log(setup) -> None:
    client, fake = setup
    fid = film_id(client)
    fake.state = "play"
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"})
    assert r.status_code == 200
    session_id = r.json()["session_id"]
    assert client.get(f"/api/sessions/{session_id}").json()["launch_check"] == "ok"
    assert client.get("/api/prompt").json()["id"] == session_id
    r = client.post(
        f"/api/sessions/{session_id}/log",
        json={"watched_date": "2026-12-16", "rating": 4.5, "review": "Great", "liked": True, "rewatch": False, "tags": ["horror"]},
    )
    assert r.json()["post_state"] == "posted"
    assert client.get("/api/prompt").json() is None


def test_close(setup) -> None:
    client, _ = setup
    session_id = client.post(f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}).json()["session_id"]
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert r.json()["status"] == "unfinished"
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")


def test_error_mapping(setup) -> None:
    client, fake = setup
    fid = film_id(client)
    r = client.get("/api/sessions/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "netflix", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")
    fake.forbid_control = True
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (503, "tv_control_disabled")
    fake.forbid_control = False
    fake.down = True
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (503, "tv_unreachable")


def test_rating_validation(setup) -> None:
    client, _ = setup
    r = client.post("/api/sessions/1/log", json={"watched_date": "2026-12-16", "rating": 4.3})
    assert r.status_code == 422


def test_letterboxd_missing_maps_to_503(tmp_path: Path) -> None:
    def missing(args: list[str]) -> str:
        raise LbdMissing(args[0], "'lbd' not found on PATH")

    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(missing), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"])
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "the-thing"})
    assert (r.status_code, r.json()["error"]) == (503, "letterboxd_unavailable")


def test_justwatch_failure_maps_to_502(tmp_path: Path) -> None:
    class DownJustWatch(StubJustWatch):
        def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> str | None:
            raise JustWatchError("JustWatch unreachable: no route")

    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), DownJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"])
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": SLUG})
    assert (r.status_code, r.json()["error"]) == (502, "justwatch_error")


def test_serves_ui(setup) -> None:
    client, _ = setup
    assert "tvhub" in client.get("/").text
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_api.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'tvhub.api'`.

- [ ] **Step 3: Implement `src/tvhub/api.py`**

```python
"""FastAPI routes. Thin: every route delegates to Hub."""

from datetime import date
from pathlib import Path
from typing import Literal

from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .core import Conflict, Hub, NotFound
from .justwatch import JustWatchError
from .letterboxd import LbdError, LbdMissing
from .models import LogRequest
from .roku import RokuControlDisabled, RokuError, RokuUnreachable


class PlayBody(BaseModel):
    service_id: str
    kind: Literal["deep_link", "open"]


class LogBody(BaseModel):
    watched_date: date
    rating: float | None = Field(default=None, ge=0.5, le=5.0, multiple_of=0.5)
    review: str | None = None
    liked: bool = False
    rewatch: bool = False
    tags: list[str] = []


class CloseBody(BaseModel):
    status: Literal["unfinished", "not_watched"]


# FastAPI picks the handler of the most specific class in the exception's MRO.
_ERRORS: list[tuple[type[Exception], int, str]] = [
    (RokuControlDisabled, 503, "tv_control_disabled"),
    (RokuUnreachable, 503, "tv_unreachable"),
    (RokuError, 502, "tv_unreachable"),
    (LbdMissing, 503, "letterboxd_unavailable"),
    (LbdError, 502, "letterboxd_error"),
    (JustWatchError, 502, "justwatch_error"),
    (NotFound, 404, "not_found"),
    (Conflict, 409, "conflict"),
    (ValueError, 400, "bad_request"),
]


def create_app(hub: Hub, static_dir: Path | None = None) -> FastAPI:
    app = FastAPI(title="tvhub")

    for exc_type, status, code in _ERRORS:

        def handler(_: Request, exc: Exception, status: int = status, code: str = code) -> JSONResponse:
            return JSONResponse({"error": code, "detail": str(exc)}, status_code=status)

        app.add_exception_handler(exc_type, handler)

    @app.get("/api/health")
    def health() -> dict:
        return {"tv": hub.tv_status()}

    @app.get("/api/films")
    def film(ref: str) -> dict:
        return hub.film_detail(ref)

    @app.post("/api/films/{film_id}/play")
    def play(film_id: int, body: PlayBody, background: BackgroundTasks) -> dict:
        session_id, plan = hub.play(film_id, body.service_id, body.kind)
        background.add_task(hub.verify_launch, session_id, plan)
        return {"session_id": session_id, "plan": plan}

    @app.get("/api/sessions/{session_id}")
    def session(session_id: int) -> dict:
        return hub.session(session_id)

    @app.get("/api/prompt")
    def prompt() -> dict | None:
        return hub.prompt()

    @app.post("/api/sessions/{session_id}/log")
    def log_session(session_id: int, body: LogBody) -> dict:
        req = LogRequest(
            watched_date=body.watched_date,
            rating=body.rating,
            review=(body.review or "").strip() or None,
            liked=body.liked,
            rewatch=body.rewatch,
            tags=tuple(t.strip() for t in body.tags if t.strip()),
        )
        return hub.log(session_id, req)

    @app.post("/api/sessions/{session_id}/close")
    def close(session_id: int, body: CloseBody) -> dict:
        return hub.close(session_id, body.status)

    if static_dir is not None and static_dir.is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    return app
```

- [ ] **Step 4: Create `src/tvhub/cli/serve.py` and register it**

```python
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
    uvicorn.run(create_app(hub, UI_DIR), host=config.host, port=config.port)
```

In `src/tvhub/cli/__init__.py`: `from . import lb, play, probe, serve` and `COMMANDS = (probe, lb, play, serve)`.

- [ ] **Step 5: Run tests**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/api.py src/tvhub/cli tests/test_api.py
git commit -m "feat: add HTTP API and tvhub serve"
```

### Checkpoint 5 — API over the LAN (controller + user)

- [ ] **C5.1** User runs in an elevated `pwsh`: `New-NetFirewallRule -DisplayName 'tvhub 8765' -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow -Profile Private`.
- [ ] **C5.2** Start `uv run tvhub serve`. From the PC: `curl http://127.0.0.1:8765/api/health` → `{"tv":"connected"}`.
- [ ] **C5.3** On the phone (same Wi-Fi): open `http://<pc-ip>:8765/api/health` and `http://<pc-ip>:8765/api/films?ref=<tubi film slug>`; both return JSON.
- [ ] **C5.4** From the PC: `curl -X POST -H "content-type: application/json" -d '{"service_id":"tubi","kind":"deep_link"}' http://127.0.0.1:8765/api/films/<film id>/play` → film plays; 10 s later `curl http://127.0.0.1:8765/api/sessions/<id>` shows `"launch_check":"ok"`. Close the session with `/close` `{"status":"not_watched"}`.
- [ ] **C5.5 Record** in the ledger. **Gate:** C5.3 and C5.4 must pass.

---

## Iteration 6 — Phone UI

### Task 6.1: Svelte PWA (lookup, play, prompt, log)

**Files:**
- Create: `frontend/package.json`, `frontend/tsconfig.json`, `frontend/svelte.config.js`, `frontend/vite.config.ts`, `frontend/index.html`, `frontend/public/manifest.webmanifest`, `frontend/public/icon.svg`, `frontend/src/main.ts`, `frontend/src/app.css`, `frontend/src/vite-env.d.ts`, `frontend/src/lib/api.ts`, `frontend/src/lib/LogForm.svelte`, `frontend/src/App.svelte`

**Interfaces:**
- Consumes: the HTTP API table in Task 5.1 (JSON shapes as returned by `Hub`).
- Produces: `frontend/dist/` (served by `tvhub serve`).

- [ ] **Step 1: Create `frontend/package.json` and install dependencies**

```json
{
  "name": "tvhub-frontend",
  "private": true,
  "version": "0.1.0",
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "vite build",
    "check": "svelte-check --tsconfig ./tsconfig.json"
  }
}
```

Run: `cd frontend && npm install -D vite @sveltejs/vite-plugin-svelte svelte svelte-check typescript @tsconfig/svelte`
Expected: `package.json` gains `devDependencies`; `package-lock.json` created.

- [ ] **Step 2: Create config and entry files**

`frontend/tsconfig.json`:

```json
{
  "extends": "@tsconfig/svelte/tsconfig.json",
  "compilerOptions": {
    "target": "ES2022",
    "module": "ESNext",
    "moduleResolution": "bundler",
    "strict": true,
    "verbatimModuleSyntax": true,
    "noEmit": true,
    "types": ["vite/client"]
  },
  "include": ["src/**/*.ts", "src/**/*.svelte"]
}
```

`frontend/svelte.config.js`:

```js
import { vitePreprocess } from '@sveltejs/vite-plugin-svelte';

export default { preprocess: vitePreprocess() };
```

`frontend/vite.config.ts`:

```ts
import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';

export default defineConfig({
  plugins: [svelte()],
  server: { proxy: { '/api': 'http://127.0.0.1:8765' } },
});
```

`frontend/index.html`:

```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
    <meta name="theme-color" content="#141414" />
    <link rel="manifest" href="/manifest.webmanifest" />
    <link rel="icon" href="/icon.svg" type="image/svg+xml" />
    <title>tvhub</title>
  </head>
  <body>
    <div id="app"></div>
    <script type="module" src="/src/main.ts"></script>
  </body>
</html>
```

`frontend/public/manifest.webmanifest`:

```json
{
  "name": "tvhub",
  "short_name": "tvhub",
  "start_url": "/",
  "display": "standalone",
  "background_color": "#141414",
  "theme_color": "#141414",
  "icons": [{ "src": "/icon.svg", "sizes": "any", "type": "image/svg+xml" }]
}
```

`frontend/public/icon.svg`:

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#141414"/>
  <rect x="10" y="16" width="44" height="28" rx="4" fill="none" stroke="#e8b04a" stroke-width="4"/>
  <path d="M28 24 L38 30 L28 36 Z" fill="#e8b04a"/>
  <path d="M22 50 H42" stroke="#e8b04a" stroke-width="4" stroke-linecap="round"/>
</svg>
```

`frontend/src/vite-env.d.ts`:

```ts
/// <reference types="svelte" />
/// <reference types="vite/client" />
```

`frontend/src/main.ts`:

```ts
import { mount } from 'svelte';
import './app.css';
import App from './App.svelte';

mount(App, { target: document.getElementById('app')! });
```

`frontend/src/app.css`:

```css
:root {
  color-scheme: dark;
  --bg: #141414;
  --surface: #1f1f1f;
  --border: #333;
  --fg: #eee;
  --muted: #999;
  --accent: #e8b04a;
  --ok: #4caf50;
  --bad: #e5534b;
  font-family: system-ui, sans-serif;
  background: var(--bg);
  color: var(--fg);
}
body { margin: 0; }
main { max-width: 640px; margin: 0 auto; padding: 1rem; display: grid; gap: 1rem; }
header { display: flex; align-items: center; justify-content: space-between; }
h1 { font-size: 1.25rem; margin: 0; }
.card { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 1rem; display: grid; gap: 0.75rem; }
.row { display: flex; gap: 0.5rem; flex-wrap: wrap; align-items: center; }
input, select, textarea, button { font: inherit; color: inherit; background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 0.6rem 0.8rem; }
input[type='checkbox'] { width: 1.2rem; height: 1.2rem; }
textarea { min-height: 6rem; width: 100%; box-sizing: border-box; }
.grow { flex: 1; min-width: 0; }
button { cursor: pointer; min-height: 44px; }
button.primary { background: var(--accent); color: #111; border-color: var(--accent); font-weight: 600; }
button:disabled { opacity: 0.5; }
.film { display: grid; grid-template-columns: 96px 1fr; gap: 1rem; }
.film img { width: 96px; border-radius: 6px; }
.muted { color: var(--muted); }
.error { border-color: var(--bad); color: var(--bad); }
.dot { width: 0.75rem; height: 0.75rem; border-radius: 50%; display: inline-block; margin-right: 0.4rem; background: var(--muted); }
.dot.connected { background: var(--ok); }
.dot.unreachable, .dot.control_disabled { background: var(--bad); }
```

- [ ] **Step 3: Create `frontend/src/lib/api.ts`**

```ts
export type PlanKind = 'deep_link' | 'open';

export type Plan = {
  service_id: string;
  service_name: string;
  kind: PlanKind;
  channel_id: string;
  content_id: string | null;
  media_type: string | null;
  post_launch_key: string | null;
  link_source: 'manual' | 'auto' | null;
  verified: boolean;
};

export type Film = {
  id: number;
  letterboxd_slug: string;
  title: string;
  year: number | null;
  poster_url: string | null;
  runtime: number | null;
  director: string | null;
};

export type Offer = { service_id: string; service_name: string; target_url: string };
export type FilmDetail = { film: Film; plans: Plan[]; offers: Offer[] };

export type Session = {
  id: number;
  film_id: number;
  service_id: string;
  plan: string;
  status: 'playing' | 'finished' | 'unfinished' | 'not_watched';
  started_at: string;
  last_position_s: number | null;
  duration_s: number | null;
  launch_check: 'pending' | 'ok' | 'failed';
  title: string;
  poster_url: string | null;
};

export type TvState = 'connected' | 'unreachable' | 'control_disabled';
export type LogBody = {
  watched_date: string;
  rating: number | null;
  review: string | null;
  liked: boolean;
  rewatch: boolean;
  tags: string[];
};
export type LogResult = { diary_entry_id: number; post_state: 'posted' | 'pending'; error: string | null };

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : JSON.stringify(data?.detail ?? res.statusText);
    throw new ApiError(res.status, data?.error ?? `http_${res.status}`, detail);
  }
  return data as T;
}

export const api = {
  health: () => call<{ tv: TvState }>('GET', '/api/health'),
  film: (ref: string) => call<FilmDetail>('GET', `/api/films?ref=${encodeURIComponent(ref)}`),
  play: (filmId: number, plan: Plan) =>
    call<{ session_id: number; plan: Plan }>('POST', `/api/films/${filmId}/play`, {
      service_id: plan.service_id,
      kind: plan.kind,
    }),
  session: (id: number) => call<Session>('GET', `/api/sessions/${id}`),
  prompt: () => call<Session | null>('GET', '/api/prompt'),
  log: (id: number, body: LogBody) => call<LogResult>('POST', `/api/sessions/${id}/log`, body),
  close: (id: number, status: 'unfinished' | 'not_watched') =>
    call<Session>('POST', `/api/sessions/${id}/close`, { status }),
};

const MESSAGES: Record<string, string> = {
  tv_unreachable: 'TV not reachable. Is it on and on the same Wi-Fi?',
  tv_control_disabled:
    'The TV refused control. Enable Settings > System > Advanced system settings > Control by mobile apps.',
  letterboxd_unavailable: 'lbd is not installed or not on PATH on the server.',
  letterboxd_error: 'Letterboxd request failed.',
  justwatch_error: 'Could not get streaming availability from JustWatch.',
  bad_request: 'Enter a Letterboxd film URL or slug (e.g. https://letterboxd.com/film/the-thing/).',
};

export function describe(e: unknown): string {
  if (e instanceof ApiError) return `${MESSAGES[e.code] ?? e.code} (${e.message})`;
  return String(e);
}
```

- [ ] **Step 4: Create `frontend/src/lib/LogForm.svelte`**

```svelte
<script lang="ts">
  import { api, describe, type LogResult, type Session } from './api';

  let { session, ondone }: { session: Session; ondone: () => void } = $props();

  const RATINGS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5];
  let watchedDate = $state(new Date(session.started_at).toLocaleDateString('en-CA'));
  let rating = $state<number | null>(null);
  let review = $state('');
  let liked = $state(false);
  let rewatch = $state(false);
  let tags = $state('');
  let result = $state<LogResult | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  async function submit(event: SubmitEvent) {
    event.preventDefault();
    busy = true;
    error = null;
    try {
      result = await api.log(session.id, {
        watched_date: watchedDate,
        rating,
        review: review.trim() || null,
        liked,
        rewatch,
        tags: tags.split(',').map((t) => t.trim()).filter(Boolean),
      });
      if (result.post_state === 'posted') ondone();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

<form class="card" onsubmit={submit}>
  <strong>Log “{session.title}”</strong>
  <div class="row">
    <label>Watched <input type="date" bind:value={watchedDate} required /></label>
    <label>
      Rating
      <select bind:value={rating}>
        <option value={null}>No rating</option>
        {#each RATINGS as r}<option value={r}>{r} ★</option>{/each}
      </select>
    </label>
  </div>
  <textarea placeholder="Review (optional)" bind:value={review}></textarea>
  <input placeholder="Tags, comma-separated" bind:value={tags} />
  <div class="row">
    <label><input type="checkbox" bind:checked={liked} /> Like</label>
    <label><input type="checkbox" bind:checked={rewatch} /> Rewatch</label>
  </div>
  {#if error}<p class="error">{error}</p>{/if}
  {#if result?.post_state === 'pending'}
    <p class="error">Saved locally, but posting to Letterboxd failed: {result.error}. It will be retried when the server restarts.</p>
    <button type="button" onclick={ondone}>OK</button>
  {:else}
    <button class="primary" type="submit" disabled={busy}>{busy ? 'Posting…' : 'Post to Letterboxd'}</button>
  {/if}
</form>
```

- [ ] **Step 5: Create `frontend/src/App.svelte`**

```svelte
<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type FilmDetail, type Plan, type Session, type TvState } from './lib/api';
  import LogForm from './lib/LogForm.svelte';

  const TV_LABEL: Record<TvState, string> = {
    connected: 'TV connected',
    unreachable: 'TV unreachable',
    control_disabled: 'TV control disabled',
  };

  let tv = $state<TvState | null>(null);
  let prompt = $state<Session | null>(null);
  let ref = $state('');
  let detail = $state<FilmDetail | null>(null);
  let current = $state<Session | null>(null);
  let logging = $state<Session | null>(null);
  let error = $state<string | null>(null);
  let busy = $state(false);

  function fmt(seconds: number | null): string {
    if (seconds === null) return '?';
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    return h ? `${h}h${String(m).padStart(2, '0')}` : `${m} min`;
  }

  async function refresh() {
    try {
      tv = (await api.health()).tv;
      prompt = await api.prompt();
    } catch (e) {
      error = describe(e);
    }
  }
  onMount(refresh);

  async function lookup(event: SubmitEvent) {
    event.preventDefault();
    error = null;
    busy = true;
    try {
      detail = await api.film(ref);
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function play(plan: Plan) {
    if (!detail) return;
    error = null;
    busy = true;
    try {
      const { session_id } = await api.play(detail.film.id, plan);
      current = await api.session(session_id);
      while (current.launch_check === 'pending') {
        await new Promise((r) => setTimeout(r, 2000));
        current = await api.session(session_id);
      }
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function close(session: Session, status: 'unfinished' | 'not_watched') {
    try {
      await api.close(session.id, status);
      if (current?.id === session.id) current = null;
      await refresh();
    } catch (e) {
      error = describe(e);
    }
  }

  async function logged() {
    if (current?.id === logging?.id) current = null;
    logging = null;
    await refresh();
  }
</script>

<main>
  <header>
    <h1>tvhub</h1>
    {#if tv}<span><span class="dot {tv}"></span>{TV_LABEL[tv]}</span>{/if}
  </header>

  {#if error}<div class="card error">{error}</div>{/if}

  {#if logging}
    <LogForm session={logging} ondone={logged} />
  {:else if prompt && prompt.id !== current?.id}
    <div class="card">
      <span>
        You started <strong>{prompt.title}</strong> on {new Date(prompt.started_at).toLocaleString()}
        {#if prompt.last_position_s !== null}(stopped at ~{fmt(prompt.last_position_s)} of {fmt(prompt.duration_s)}){/if}
      </span>
      <div class="row">
        <button class="primary" onclick={() => (logging = prompt)}>Finished: log it</button>
        <button onclick={() => prompt && close(prompt, 'unfinished')}>Didn't finish</button>
        <button onclick={() => prompt && close(prompt, 'not_watched')}>Didn't watch</button>
      </div>
    </div>
  {/if}

  <form class="card" onsubmit={lookup}>
    <div class="row">
      <input class="grow" placeholder="Letterboxd film URL or slug" bind:value={ref} required />
      <button class="primary" type="submit" disabled={busy}>Find</button>
    </div>
  </form>

  {#if detail}
    <div class="card">
      <div class="film">
        {#if detail.film.poster_url}<img src={detail.film.poster_url} alt="" />{:else}<div></div>{/if}
        <div>
          <strong>{detail.film.title}</strong>
          <div class="muted">
            {detail.film.year ?? ''}{#if detail.film.director} · {detail.film.director}{/if}{#if detail.film.runtime} · {detail.film.runtime} min{/if}
          </div>
        </div>
      </div>
      {#if detail.plans.length === 0}
        <p class="muted">Not streaming on your services.</p>
        {#if detail.offers.length}
          <p class="muted">Available on: {detail.offers.map((o) => o.service_name).join(', ')}</p>
        {/if}
      {:else}
        {#each detail.plans as plan, i}
          <button class:primary={i === 0} disabled={busy} onclick={() => play(plan)}>
            {plan.kind === 'deep_link' ? 'Play' : 'Open'} on {plan.service_name}{plan.verified ? ' ✓' : ''}
          </button>
        {/each}
      {/if}
    </div>
  {/if}

  {#if current}
    <div class="card">
      {#if current.launch_check === 'pending'}
        <span>Starting {current.title}… checking the TV.</span>
      {:else if current.launch_check === 'ok'}
        <span>Playing {current.title} ✓</span>
      {:else}
        <span class="error">Didn't start? Try another option above, or start it with the remote.</span>
      {/if}
      <div class="row">
        <button onclick={() => (logging = current)}>Finished: log it</button>
        <button onclick={() => current && close(current, 'unfinished')}>Didn't finish</button>
      </div>
    </div>
  {/if}
</main>
```

- [ ] **Step 6: Type-check and build**

Run: `cd frontend && npm run check`
Expected: `svelte-check found 0 errors and 0 warnings` (fix any warning).
Run: `cd frontend && npm run build`
Expected: `frontend/dist/index.html` and `frontend/dist/manifest.webmanifest` exist.

- [ ] **Step 7: Commit**

```bash
git add frontend/package.json frontend/package-lock.json frontend/tsconfig.json frontend/svelte.config.js frontend/vite.config.ts frontend/index.html frontend/public frontend/src
git commit -m "feat: add Svelte PWA for lookup, play, prompt and log"
```

### Checkpoint 6 — full flow on the phone (controller + user)

- [ ] **C6.1** Restart `uv run tvhub serve`. On the phone open `http://<pc-ip>:8765/`: header shows "TV connected".
- [ ] **C6.2** Paste a Tubi film's Letterboxd URL → Find → poster, year, director and "Play on Tubi" appear.
- [ ] **C6.3** Play → the film plays on the TV; the card changes to "Playing … ✓".
- [ ] **C6.4** Reload the page: the prompt shows the film. "Finished: log it" → choose rating/review → Post. User confirms the entry on letterboxd.com; the prompt disappears.
- [ ] **C6.5** Add the page to the home screen; it opens standalone.
- [ ] **C6.6 Record** in the ledger. **Gate:** C6.1–C6.4 must pass. **M1 for Tubi is done here.**

---

## Iteration 7 — Prime Video

### Checkpoint 7a — Prime on the real TV first (controller + user)

- [ ] **C7a.1** Find a film included with Prime: `uv run tvhub jw offers <film>` shows an `amazonprimevideo` (or `amazonprimevideowithads`) line with `gti=amzn1.dv.gti.…` (e.g. `charade`).
- [ ] **C7a.2** `uv run tvhub probe launch 13 --content-id <amzn1.dv.gti.…> --key Select`. User reports: plays / detail page / profile picker / app home.
- [ ] **C7a.3** If not playing, try without `--key`, then with `--key Play`. Record the outcome and the working key.
- [ ] **C7a.4 Record** in the ledger and the spec's §4 facts table. Choose the Task 7.1 branch: **A** (GTI deep link works, with key K) or **B** (GTI rejected → Prime is open-channel only in M1; GTI→ASIN resolution is moved to M2 in the spec).

### Task 7.1: Prime rule and cross-service ordering

**Files:**
- Modify: `src/tvhub/resolver.py` (`RULES`), `src/tvhub/config.py` (`DEFAULT_SERVICES`), `config.example.toml`, `tests/test_resolver.py`, `tests/test_core.py`
- Test: `tests/test_resolver.py`, `tests/test_core.py`, `tests/test_config.py`

**Interfaces:**
- Consumes: Checkpoint 7a branch (A with key K, or B).
- Produces: `rule_for("prime")`; `DEFAULT_SERVICES = ("tubi", "prime")`.

- [ ] **Step 1: Write failing tests** — append to `tests/test_resolver.py`:

```python
PRIME_GTI = "amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2"
STARZ = StreamOffer(
    "amazonstarz", "Starz Amazon Channel",
    "https://app.primevideo.com/detail?gti=amzn1.dv.gti.e2a9f72d-7882-9049-4311-e74d8360643a",
)
PRIME_ADS = StreamOffer("amazonprimevideowithads", "Amazon Prime Video with Ads", PRIME.target_url)


def test_prime_offer_is_recognised_and_amazon_channels_are_not() -> None:
    assert offered_services([PRIME, STARZ]) == {"prime"}
    assert offered_services([PRIME_ADS]) == {"prime"}
    assert offered_services([STARZ]) == set()


def test_build_plans_orders_by_tier_then_priority() -> None:
    services = [svc("tubi", 0, "41468"), svc("prime", 1, "13")]
    links = [
        Link("tubi", "675222", "movie", "auto", False),
        Link("prime", PRIME_GTI, "movie", "auto", True),
    ]
    plans = build_plans(services, links, offered={"tubi", "prime"})
    # A verified link beats an unverified one even on a lower-priority service.
    assert [(p.service_id, p.kind) for p in plans] == [("prime", "deep_link"), ("tubi", "deep_link")]
    unverified = [Link("tubi", "675222", "movie", "auto", False), Link("prime", PRIME_GTI, "movie", "auto", False)]
    assert [p.service_id for p in build_plans(services, unverified, {"tubi", "prime"})] == ["tubi", "prime"]


def test_deep_link_plans_come_before_open_plans() -> None:
    services = [svc("prime", 0, "13"), svc("tubi", 1, "41468")]
    plans = build_plans(services, [Link("tubi", "675222", "movie", "auto", False)], offered={"tubi", "prime"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link"), ("prime", "open")]
```

Branch A also appends:

```python
def test_prime_link_from_gti() -> None:
    assert links_from_offers([PRIME])["prime"] == (PRIME_GTI, "movie")
    assert rule_for("prime").post_launch_key == "<K from C7a>"
```

Branch B instead appends:

```python
def test_prime_has_no_deep_link_in_m1() -> None:
    assert "prime" not in links_from_offers([PRIME])
    assert offered_services([PRIME]) == {"prime"}
```

In `tests/test_resolver.py`, `test_links_from_offers_extracts_tubi_id_and_ignores_unknown_services` becomes (branch A) `assert links_from_offers([NETFLIX, PRIME, TUBI]) == {"tubi": ("675222", "movie"), "prime": (PRIME_GTI, "movie")}`; in branch B it stays as it is.

In `tests/test_core.py`, change the fixture's `["tubi"]` to `["tubi", "prime"]`, and in `test_film_detail_returns_tubi_plan` change the expected plans to `[("tubi", "deep_link", "675222"), ("prime", "deep_link", PRIME_GTI)]` for branch A or `[("tubi", "deep_link", "675222"), ("prime", "open", None)]` for branch B (define `PRIME_GTI` at the top of the file). Branch A also appends:

```python
def test_play_prime_presses_post_launch_key(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.calls.clear()
    hub.play(fid, "prime", "deep_link")
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("POST", f"/keypress/{rule_for('prime').post_launch_key}"),
    ]
    assert sleeps == [POST_LAUNCH_WAIT_S]
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_resolver.py tests/test_core.py -v`
Expected: FAIL with `KeyError: 'prime'`.

- [ ] **Step 3: Add the Prime rule** to `RULES` in `src/tvhub/resolver.py`, after the Tubi rule:

Branch A:

```python
    ServiceRule(
        id="prime",
        name="Prime Video",
        channel_id="13",
        app_name_re=r"^Prime Video",
        offer_service_re=r"^amazonprimevideo(withads)?$",
        url_re=r"[?&]gti=(amzn1\.dv\.gti\.[0-9a-f-]+)",
        post_launch_key="<K from C7a>",
    ),
```

Branch B:

```python
    ServiceRule(
        id="prime",
        name="Prime Video",
        channel_id="13",
        app_name_re=r"^Prime Video",
        offer_service_re=r"^amazonprimevideo(withads)?$",
        url_re=r"(?!)",  # <date>: the Roku Prime app rejected GTI content ids (Checkpoint 7a); open-channel only
    ),
```

- [ ] **Step 4: Update defaults** — `src/tvhub/config.py`: `DEFAULT_SERVICES: tuple[str, ...] = ("tubi", "prime")`. `config.example.toml`: comment `# Known: tubi, prime` and `services = ["tubi", "prime"]`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/resolver.py src/tvhub/config.py config.example.toml tests
git commit -m "feat: add Prime Video service rule"
```

### Checkpoint 7b — Prime end to end (controller + user)

- [ ] **C7b.1** Add `"prime"` to `services` in the local `config.toml` (user chooses the priority order). Restart `uv run tvhub serve`.
- [ ] **C7b.2** On the phone, find a Prime-included film → "Play on Prime Video" (branch A) or "Open on Prime Video" (branch B) → expected TV behaviour from Checkpoint 7a.
- [ ] **C7b.3** For a film on both Tubi and Prime, the plan order matches the config priority (and a verified link wins).
- [ ] **C7b.4 Record** in the ledger. **Gate:** C7b.2 must pass.

---

## Iteration 8 — Crave

### Checkpoint 8a — Crave on the real TV first (controller + user)

- [ ] **C8a.1** `uv run tvhub probe info` → record the Crave app id and its exact name.
- [ ] **C8a.2** Find a Crave film: `uv run tvhub jw offers oppenheimer-2023` shows a `crave` line with `crave.ca/en/movie/oppenheimer-61743` (or use any current Crave film; the id is the trailing number). The Prime-billed `amazoncrave` line is a different subscription and must not be used.
- [ ] **C8a.3** `uv run tvhub probe launch <crave app id> --content-id 61743`; if not playing, retry with `--key Select`, then `--key Play`. User reports the outcome.
- [ ] **C8a.4 Record** in the ledger and the spec's §4 facts table. Choose the Task 8.1 branch: **A** (deep link works, with key K or none) or **B** (rejected → Crave is open-channel only in M1).

### Task 8.1: Crave rule and channel discovery

**Files:**
- Modify: `src/tvhub/resolver.py` (`RULES`), `src/tvhub/core.py` (add `resolve_channels`, call it from `startup`), `src/tvhub/config.py`, `config.example.toml`, `tests/test_resolver.py`, `tests/test_core.py`, `tests/test_library.py`

**Interfaces:**
- Consumes: Checkpoint 8a branch; the Crave app name recorded at C8a.1 (the rule's `app_name_re` must match it; the plan assumes it starts with `Crave`).
- Produces: `rule_for("crave")` with `channel_id=None`; `Hub.resolve_channels() -> None` (fills missing channel ids from `/query/apps` by `app_name_re`; logs a warning for services with no matching app); `Hub.startup()` calls it and logs `RokuError` as a warning; `DEFAULT_SERVICES = ("tubi", "prime", "crave")`.

The Crave channel id is discovered from the TV rather than hard-coded because it was not documented anywhere; `sync_services` already keeps a discovered id (`COALESCE`).

- [ ] **Step 1: Write failing tests**

Append to `tests/test_resolver.py`:

```python
CRAVE = StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743")


def test_crave_rule_discovers_channel() -> None:
    assert rule_for("crave").channel_id is None
    assert offered_services([CRAVE]) == {"crave"}
```

Branch A also appends `assert links_from_offers([CRAVE]) == {"crave": ("61743", "movie")}` inside that test; branch B appends `assert links_from_offers([CRAVE]) == {}`.

Append to `tests/test_library.py`:

```python
def test_sync_services_keeps_discovered_channel(conn) -> None:
    with conn:
        library.sync_services(conn, RULES, ["tubi", "crave"])
        library.set_channel_id(conn, "crave", "12345")
        library.sync_services(conn, RULES, ["tubi", "crave"])
    assert library.get_service(conn, "crave").channel_id == "12345"
```

Append to `tests/test_core.py` (and add `from tvhub import db, library` to its imports):

```python
def test_startup_resolves_crave_channel_from_apps(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi", "crave"], sleep=lambda s: None)
    hub.startup()
    conn = db.connect(tmp_path / "t.db")
    assert library.get_service(conn, "crave").channel_id == "99999"
    conn.close()


def test_startup_survives_tv_down_and_crave_has_no_plan(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.down = True
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi", "crave"], sleep=lambda s: None)
    hub.startup()  # must not raise
    services = [p["service_id"] for p in hub.film_detail(SLUG)["plans"]]
    assert services == ["tubi"]  # Crave has no channel id yet, so no plan
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_resolver.py tests/test_library.py tests/test_core.py -v`
Expected: FAIL with `KeyError: 'crave'` / `ValueError: unknown service(s) in config: crave`.

- [ ] **Step 3: Add the Crave rule** to `RULES`, after Prime:

Branch A:

```python
    ServiceRule(
        id="crave",
        name="Crave",
        channel_id=None,  # discovered from /query/apps
        app_name_re=r"^Crave",
        offer_service_re=r"^crave$",
        url_re=r"crave\.ca/[a-z]{2}/movie/[a-z0-9-]+-(\d+)",
        post_launch_key=None,  # or the key K recorded at C8a.3
    ),
```

Branch B: the same, with `url_re=r"(?!)",  # <date>: the Roku Crave app ignored crave.ca ids (Checkpoint 8a); open-channel only`.

- [ ] **Step 4: Add channel discovery to `src/tvhub/core.py`**

Add `import re` and change the resolver import to `from .resolver import RULES, build_plans, links_from_offers, offered_services, plan_for, rule_for`. Add this method to `Hub` (after `startup`):

```python
    def resolve_channels(self) -> None:
        with self._db() as conn:
            missing = [s for s in library.list_services(conn) if s.channel_id is None]
        if not missing:
            return
        apps = self.roku().apps()
        with self._db() as conn:
            for service in missing:
                pattern = rule_for(service.id).app_name_re
                app = next((a for a in apps if re.search(pattern, a.name)), None)
                if app is None:
                    log.warning("no installed Roku app matches %s (%s)", service.id, pattern)
                    continue
                library.set_channel_id(conn, service.id, app.id)
```

In `startup`, between the `sync_services` block and the `retry_pending` block, insert:

```python
        try:
            self.resolve_channels()
        except RokuError as e:
            log.warning("could not resolve Roku channel ids: %s", e)
```

- [ ] **Step 5: Update defaults** — `DEFAULT_SERVICES: tuple[str, ...] = ("tubi", "prime", "crave")`; `config.example.toml`: `# Known: tubi, prime, crave` and `services = ["tubi", "prime", "crave"]`.

- [ ] **Step 6: Run tests to verify they pass**

Run: `uv run pytest -v`
Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add src/tvhub/resolver.py src/tvhub/core.py src/tvhub/config.py config.example.toml tests
git commit -m "feat: add Crave rule with Roku channel discovery"
```

### Checkpoint 8b — Crave end to end (controller + user)

- [ ] **C8b.1** Add `"crave"` to `services` in `config.toml`; restart `uv run tvhub serve`; the server log shows no "no installed Roku app matches crave" warning.
- [ ] **C8b.2** On the phone, find a Crave film → "Play on Crave" (branch A) or "Open on Crave" (branch B) → expected TV behaviour from Checkpoint 8a.
- [ ] **C8b.3** Log it; user confirms on letterboxd.com.
- [ ] **C8b.4 Record** in the ledger and the spec's §4 facts table. **M1 is complete.**
