# YouTube Search on the TV — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** From tvhub, type a YouTube query on the phone and launch the chosen video on the TV via the Data API v3 + a Roku deep link.

**Architecture:** A `YouTube` client calls the Data API `search.list`; a `launch_youtube` Hub method deep-links `/launch/837?contentId=<videoId>&mediaType=movie`, mirroring the existing `launch_toutv`. A new `YouTube.svelte` screen (modeled on `TouTv.svelte`) does search → thumbnail cards → tap to play; it lives under the bottom-nav **"Apps"** tab, which hosts TOU.TV and YouTube behind a segmented control (like the Library tab's Playlists/Diary), so the dock stays at 5 tabs. Profile-picker selection is deliberately left to the existing Remote screen (see spec).

**Tech Stack:** Python (FastAPI, httpx, pytest), Svelte 5 + TypeScript (Vitest, happy-dom). Roku ECP.

**Spec:** `docs/superpowers/specs/2026-12-23-youtube-search-design.md`

## Global Constraints

- Python 3.12+, type-checked; backend run via `uv run`, tests via `uv run pytest`.
- Frontend: `npm run check` (svelte-check) and `npm test` (vitest run).
- Secrets are **never** agent-handled: `YOUTUBE_API_KEY` is created by the user, read only via `config._secret`, and never logged.
- Error mapping convention: client errors are typed (`YouTubeError`), mapped in `api._ERRORS` to a `502` with a snake_case code.
- Existing patterns are authoritative: `toutv.py`/`stub_toutv.py`/`test_toutv.py` for the client, `launch_toutv` for the launch, `TouTv.svelte` for the tab, `Lookup.test.ts` for the component test.
- Launch must work in both `roku_mode` values: `direct` (backend sends ECP) and `remote` (backend returns an `action` the phone executes).

---

### Task 1: `YouTubeVideo` model and `YouTube` Data API client

**Files:**
- Modify: `src/tvhub/models.py` (append one dataclass)
- Create: `src/tvhub/youtube.py`
- Create: `tests/test_youtube.py`

**Interfaces:**
- Produces: `YouTubeVideo(video_id, title, channel, thumbnail_url="")` (frozen dataclass); `YouTube(api_key, transport=None).search(query) -> list[YouTubeVideo]`; `YouTubeError(Exception)`; `YOUTUBE_SEARCH_URL`, `YOUTUBE_MAX_RESULTS`.

- [ ] **Step 1: Write the failing test** — create `tests/test_youtube.py`:

```python
import httpx
import pytest

from tvhub.models import YouTubeVideo
from tvhub.youtube import YOUTUBE_MAX_RESULTS, YOUTUBE_SEARCH_URL, YouTube, YouTubeError


def video(video_id: str, title: str, channel: str, thumb: str = "") -> dict:
    return {
        "id": {"kind": "youtube#video", "videoId": video_id},
        "snippet": {"title": title, "channelTitle": channel, "thumbnails": {"medium": {"url": thumb}}},
    }


def make(key: str = "k", handler=None) -> YouTube:
    return YouTube(key, transport=httpx.MockTransport(handler))


def test_search_parses_results_and_sends_query() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": [video("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg")]})

    hits = make(handler=handle).search("rick astley")
    assert hits == [YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg")]
    url = seen["url"]
    assert url.startswith(YOUTUBE_SEARCH_URL)
    assert "q=rick+astley" in url
    assert f"maxResults={YOUTUBE_MAX_RESULTS}" in url
    assert "type=video" in url


def test_missing_key_raises() -> None:
    with pytest.raises(YouTubeError, match="YOUTUBE_API_KEY"):
        YouTube(None).search("anything")


def test_http_error_raises_with_reason() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "The API key is invalid"}})

    with pytest.raises(YouTubeError, match="403.*API key"):
        make(handler=handle).search("x")


def test_invalid_json_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    with pytest.raises(YouTubeError, match="invalid JSON"):
        make(handler=handle).search("x")


def test_malformed_shape_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"kind": "youtube#searchListResponse"})

    with pytest.raises(YouTubeError, match="items is not a list"):
        make(handler=handle).search("x")


def test_malformed_entry_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": {"kind": "youtube#video"}}]})

    with pytest.raises(YouTubeError, match="malformed"):
        make(handler=handle).search("x")


def test_unreachable_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(YouTubeError, match="unreachable"):
        make(handler=handle).search("x")


def test_missing_thumbnail_is_empty_string() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [video("abc", "T", "C")]})

    assert make(handler=handle).search("x") == [YouTubeVideo("abc", "T", "C", "")]
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run pytest tests/test_youtube.py -q`
Expected: FAIL — `ModuleNotFoundError: No module named 'tvhub.youtube'`.

- [ ] **Step 3: Add the model** — append to `src/tvhub/models.py` (after `TouTvTitle`):

```python
@dataclass(frozen=True)
class YouTubeVideo:
    video_id: str
    title: str
    channel: str
    thumbnail_url: str = ""
```

- [ ] **Step 4: Write the client** — create `src/tvhub/youtube.py`:

```python
"""Search YouTube from the Data API v3 so the phone types instead of the Roku remote."""

import httpx

from .models import YouTubeVideo

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_TIMEOUT_S = 10.0
YOUTUBE_MAX_RESULTS = 20


class YouTubeError(Exception):
    pass


class YouTube:
    def __init__(self, api_key: str | None, transport: httpx.BaseTransport | None = None) -> None:
        self._api_key = api_key
        self._transport = transport

    def search(self, query: str) -> list[YouTubeVideo]:
        if not self._api_key:
            raise YouTubeError("YOUTUBE_API_KEY is not set")
        params = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": str(YOUTUBE_MAX_RESULTS),
            "key": self._api_key,
        }
        with httpx.Client(timeout=YOUTUBE_TIMEOUT_S, transport=self._transport) as client:
            try:
                resp = client.get(YOUTUBE_SEARCH_URL, params=params)
            except httpx.TransportError as e:
                raise YouTubeError(f"YouTube unreachable: {e}") from e
        if resp.status_code != 200:
            raise YouTubeError(f"YouTube HTTP {resp.status_code}{_error_reason(resp)}")
        try:
            body = resp.json()
        except ValueError as e:
            raise YouTubeError(f"YouTube returned invalid JSON: {e}") from e
        items = body.get("items")
        if not isinstance(items, list):
            raise YouTubeError("YouTube search data is malformed: items is not a list")
        return [_parse(item) for item in items]


def _error_reason(resp: httpx.Response) -> str:
    try:
        message = resp.json().get("error", {}).get("message")
    except ValueError:
        return ""
    return f": {message}" if message else ""


def _parse(item: dict) -> YouTubeVideo:
    try:
        video_id = str(item["id"]["videoId"])
        snippet = item["snippet"]
        title = str(snippet["title"])
        channel = str(snippet["channelTitle"])
        thumbs = snippet.get("thumbnails") or {}
        thumb = str((thumbs.get("medium") or {}).get("url") or "")
    except (KeyError, TypeError) as e:
        raise YouTubeError(f"YouTube search entry is malformed: {e}") from e
    return YouTubeVideo(video_id=video_id, title=title, channel=channel, thumbnail_url=thumb)
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `uv run pytest tests/test_youtube.py -q`
Expected: PASS (8 tests).

- [ ] **Step 6: Commit**

```bash
git add src/tvhub/models.py src/tvhub/youtube.py tests/test_youtube.py
git commit -m "feat(youtube): add Data API v3 search client"
```

---

### Task 2: Config, CLI factory, and Hub methods

**Files:**
- Modify: `src/tvhub/config.py`
- Modify: `src/tvhub/cli/common.py`
- Modify: `src/tvhub/core.py`
- Create: `tests/stub_youtube.py`
- Create: `tests/test_youtube_hub.py`

**Interfaces:**
- Consumes: `YouTube`, `YouTubeError`, `YouTubeVideo` (Task 1); `rule_for` (existing).
- Produces: `Hub(..., youtube=...)` keyword arg; `hub.youtube_search(query) -> list[dict]`; `hub.launch_youtube(video_id) -> dict` returning `{"video_id": ...}` (direct) or `{"video_id": ..., "action": {"channel_id", "params", "post_launch"}}` (remote); `make_youtube(config) -> YouTube`; `StubYouTube`.

- [ ] **Step 1: Write the failing test** — create `tests/stub_youtube.py`:

```python
"""Stand-in for tvhub.youtube.YouTube in Hub/API tests."""

from tvhub.models import YouTubeVideo
from tvhub.youtube import YouTubeError


class StubYouTube:
    def __init__(self, videos: list[YouTubeVideo] | None = None, fail: bool = False) -> None:
        self.videos = list(videos if videos is not None else [])
        self.fail = fail
        self.calls = 0

    def search(self, query: str) -> list[YouTubeVideo]:
        self.calls += 1
        if self.fail:
            raise YouTubeError("YouTube unreachable: no route")
        return list(self.videos)
```

Then create `tests/test_youtube_hub.py`:

```python
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from stub_youtube import StubYouTube
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.letterboxd import Letterboxd
from tvhub.models import YouTubeVideo
from tvhub.roku import Roku


def runner(args: list[str]) -> str:
    return ""


def make_client(tmp_path: Path, stub: StubYouTube) -> tuple[TestClient, FakeRoku]:
    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], youtube=stub,
    )
    hub.startup()
    return TestClient(create_app(hub)), fake


def test_youtube_search_maps_hits(tmp_path: Path) -> None:
    stub = StubYouTube([YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/x/mqdefault.jpg")])
    client, _ = make_client(tmp_path, stub)
    r = client.get("/api/youtube/search", params={"q": "rick"})
    assert r.status_code == 200
    assert r.json() == {"results": [
        {"video_id": "dQw4w9WgXcQ", "title": "Rick Astley", "channel": "RickAstleyVEVO",
         "thumbnail_url": "https://i.ytimg.com/vi/x/mqdefault.jpg"},
    ]}
    assert stub.calls == 1


def test_youtube_search_empty_query_is_400(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, StubYouTube())
    assert client.get("/api/youtube/search", params={"q": "  "}).status_code == 400


def test_youtube_search_failure_is_502(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, StubYouTube(fail=True))
    r = client.get("/api/youtube/search", params={"q": "x"})
    assert (r.status_code, r.json()["error"]) == (502, "youtube_error")


def test_youtube_launch_deep_links_837_as_movie(tmp_path: Path) -> None:
    client, fake = make_client(tmp_path, StubYouTube())
    fake.calls.clear()
    r = client.post("/api/youtube/videos/dQw4w9WgXcQ/launch")
    assert r.status_code == 200
    assert fake.calls == [("POST", "/launch/837?contentId=dQw4w9WgXcQ&mediaType=movie")]
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run pytest tests/test_youtube_hub.py -q`
Expected: FAIL — `TypeError: Hub.__init__() got an unexpected keyword argument 'youtube'`.

- [ ] **Step 3: Add config field** — in `src/tvhub/config.py`:

After `tmdb_api_key: str | None = field(default=None, repr=False)` add:

```python
    youtube_api_key: str | None = field(default=None, repr=False)
```

In the early-return `Config(...)` (the `if not path.exists()` branch), add `youtube_api_key=_secret("YOUTUBE_API_KEY", env_file),`; in the final `return Config(...)`, add the same line after `tmdb_api_key=_secret("TMDB_API_KEY", env_file),`.

- [ ] **Step 4: Add the CLI factory** — in `src/tvhub/cli/common.py`:

Add import `from ..youtube import YouTube` alongside the other `..` imports, add:

```python
def make_youtube(config: Config) -> YouTube:
    return YouTube(config.youtube_api_key)
```

and in `make_hub`, add `youtube=make_youtube(config),` after the `tmdb=make_tmdb(config),` line.

- [ ] **Step 5: Wire the Hub** — in `src/tvhub/core.py`:

Add import `from .youtube import YouTube` near the other client imports. In `Hub.__init__`, add the parameter `youtube: YouTube | None = None,` after `tmdb: Tmdb | None = None,`, and in the body add `self.youtube = youtube if youtube is not None else YouTube(None)` after the `self.tmdb = ...` line.

Add the methods near `launch_toutv`:

```python
    def youtube_search(self, query: str) -> list[dict]:
        query = query.strip()
        if not query:
            raise ValueError("search query is empty")
        return [asdict(v) for v in self.youtube.search(query)]

    def launch_youtube(self, video_id: str) -> dict:
        video_id = video_id.strip()
        if not video_id:
            raise ValueError("video_id is empty")
        channel_id = rule_for("youtube").channel_id
        if channel_id is None:
            raise Conflict("YouTube has no Roku channel id")
        params = {"contentId": video_id, "mediaType": "movie"}
        result = {"video_id": video_id}
        if self.remote:
            return {**result, "action": {"channel_id": channel_id, "params": params, "post_launch": None}}
        self.roku().launch(channel_id, params)
        return result
```

- [ ] **Step 6: Add the API error mapping and endpoints** — in `src/tvhub/api.py`:

Add import `from .youtube import YouTubeError`. In `_ERRORS`, after `(TouTvError, 502, "toutv_error"),` add `(YouTubeError, 502, "youtube_error"),`. After the `toutv_launch` endpoint add:

```python
    @app.get("/api/youtube/search")
    def youtube_search(q: str = "") -> dict:
        return {"results": hub.youtube_search(q)}

    @app.post("/api/youtube/videos/{video_id}/launch")
    def youtube_launch(video_id: str) -> dict:
        return hub.launch_youtube(video_id)
```

- [ ] **Step 7: Run the tests to verify they pass**

Run: `uv run pytest tests/test_youtube_hub.py -q`
Expected: PASS (4 tests).

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/config.py src/tvhub/cli/common.py src/tvhub/core.py src/tvhub/api.py tests/stub_youtube.py tests/test_youtube_hub.py
git commit -m "feat(youtube): wire Data API client into config, Hub, and API"
```

---

### Task 3: Frontend API client and the Apps navigation tab

**Files:**
- Modify: `frontend/src/lib/api.ts`
- Modify: `frontend/src/lib/tv.ts`
- Modify: `frontend/src/lib/navTabs.ts`

**Interfaces:**
- Consumes: `EcpAction` (existing type in `api.ts`); `runAction`, `withTv`, `sleep`, `isNative` (existing in `tv.ts`).
- Produces: `api.youtubeSearch(q) -> Promise<{results: YouTubeVideo[]}>`; `api.youtubeLaunch(videoId) -> Promise<{video_id, action?}>`; `tv.youtubeLaunch(videoId) -> Promise<void>`; the `youtube` view/tab.

- [ ] **Step 1: Add the type and API methods** — in `frontend/src/lib/api.ts`:

After `export type TouTvTitle = { … };` add:

```ts
export type YouTubeVideo = { video_id: string; title: string; channel: string; thumbnail_url: string };
```

In the `api` object, after `toutvLaunch`, add:

```ts
  youtubeSearch: (q: string) => call<{ results: YouTubeVideo[] }>('GET', `/api/youtube/search?q=${encodeURIComponent(q)}`),
  youtubeLaunch: (videoId: string) =>
    call<{ video_id: string; action?: EcpAction }>('POST', `/api/youtube/videos/${encodeURIComponent(videoId)}/launch`),
```

- [ ] **Step 2: Add the `tv.youtubeLaunch` wrapper** — in `frontend/src/lib/tv.ts`, after `toutvLaunch` in the `tv` object:

```ts
  async youtubeLaunch(videoId: string): Promise<void> {
    if (!isNative()) {
      await api.youtubeLaunch(videoId);
      return;
    }
    const res = await api.youtubeLaunch(videoId);
    if (res.action) await withTv((c) => runAction(c, res.action as EcpAction, sleep));
  },
```

- [ ] **Step 3: Group TOU.TV and YouTube under an "Apps" tab** — in `frontend/src/lib/navTabs.ts`:

- `View` union: add `'youtube'`.
- `TabId` union: change `'toutv'` to `'apps'`.
- `TABS`: replace `{ id: 'toutv', label: 'TOU.TV', view: 'toutv' }` with `{ id: 'apps', label: 'Apps', view: 'toutv' }` (TOU.TV stays the default sub-view).
- `TAB_FOR_VIEW`: change `toutv: 'toutv',` to `toutv: 'apps',` and add `youtube: 'apps',`.
- `TITLE_FOR_VIEW`: change `toutv: 'TOU.TV',` to `toutv: 'Apps',` and add `youtube: 'Apps',`.
- Add next to `isLibraryView`:

```ts
export function isAppsView(view: View): view is 'toutv' | 'youtube' {
  return view === 'toutv' || view === 'youtube';
}
```

- [ ] **Step 4: Run the frontend check and existing tests**

Run: `npm --prefix frontend run check && npm --prefix frontend test`
Expected: type-check clean; existing `tv.test.ts` and `api.test.ts` pass (no new component yet). The dock still has 5 tabs (`BottomNav.svelte` is untouched).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/tv.ts frontend/src/lib/navTabs.ts
git commit -m "feat(youtube): add frontend API client, tv launch wrapper, and Apps tab"
```

---

### Task 4: `YouTube.svelte` tab UI

**Files:**
- Create: `frontend/src/lib/YouTube.svelte`
- Modify: `frontend/src/App.svelte`
- Create: `frontend/src/lib/YouTube.test.ts`

**Interfaces:**
- Consumes: `tv.youtubeLaunch` (Task 3), `api.youtubeSearch` (Task 3), `tvDown` prop (same shape as `TouTv.svelte`).
- Produces: a `YouTube` component with props `{ tvDown: boolean }`, no events.

- [ ] **Step 1: Write the failing test** — create `frontend/src/lib/YouTube.test.ts`:

```ts
import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type YouTubeVideo } from './api';
import { tv } from './tv';
import YouTube from './YouTube.svelte';

let destroy: (() => void) | null = null;

afterEach(() => {
  destroy?.();
  destroy = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const HIT: YouTubeVideo = { video_id: 'dQw4w9WgXcQ', title: 'Rick Astley', channel: 'RickAstleyVEVO', thumbnail_url: '' };

describe('YouTube screen', () => {
  it('searches, lists results, and launches the tapped video', async () => {
    const search = vi.spyOn(api, 'youtubeSearch').mockResolvedValue({ results: [HIT] });
    const launch = vi.spyOn(tv, 'youtubeLaunch').mockResolvedValue(undefined as never);

    const component = mount(YouTube, { target: document.body, props: { tvDown: false } });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'rick astley';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await vi.waitFor(() => expect(search).toHaveBeenCalledWith('rick astley'));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Rick Astley'));

    const play = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.includes('Rick Astley'))!;
    play.click();
    await vi.waitFor(() => expect(launch).toHaveBeenCalledWith('dQw4w9WgXcQ'));
  });
});
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `npm --prefix frontend test -- YouTube.test.ts`
Expected: FAIL — cannot import `./YouTube.svelte`.

- [ ] **Step 3: Write the component** — create `frontend/src/lib/YouTube.svelte`:

```svelte
<script lang="ts">
  import { api, describe, type YouTubeVideo } from './api';
  import { tv } from './tv';

  let { tvDown }: { tvDown: boolean } = $props();

  let query = '';
  let busy = false;
  let error = '';
  let results: YouTubeVideo[] | null = null;
  let playing: YouTubeVideo | null = null;

  async function search(e: Event) {
    e.preventDefault();
    const q = query.trim();
    if (!q) return;
    busy = true;
    error = '';
    try {
      results = (await api.youtubeSearch(q)).results;
    } catch (err) {
      error = describe(err);
      results = null;
    } finally {
      busy = false;
    }
  }

  async function play(video: YouTubeVideo) {
    playing = video;
    error = '';
    try {
      await tv.youtubeLaunch(video.video_id);
    } catch (err) {
      error = describe(err);
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}

<form class="row" onsubmit={search}>
  <input class="grow" placeholder="Search YouTube" bind:value={query} />
  <button class="primary" type="submit" disabled={busy || tvDown}>Search</button>
</form>

{#if playing}
  <div class="card playing">
    <div class="row">
      <strong>{playing.title}</strong>
    </div>
    <p class="muted">Pick your profile on the TV (or the Remote tab) to start playback.</p>
  </div>
{/if}

{#if results === null}
  {#if !error}<p class="muted">Type a query to search YouTube.</p>{/if}
{:else if results.length === 0}
  <div class="card"><p class="muted">No videos found</p></div>
{:else}
  <div class="list">
    {#each results as video (video.video_id)}
      <button type="button" class="card video" onclick={() => play(video)}>
        {#if video.thumbnail_url}
          <img src={video.thumbnail_url} alt="" loading="lazy" />
        {:else}
          <span class="thumb" aria-hidden="true"></span>
        {/if}
        <span class="meta">
          <strong>{video.title}</strong>
          <span class="muted">{video.channel}</span>
        </span>
      </button>
    {/each}
  </div>
{/if}

<style>
  .playing { border-color: var(--accent); }
  .video { display: flex; gap: 0.75rem; align-items: center; width: 100%; text-align: left; }
  .video img, .thumb { width: 120px; aspect-ratio: 16 / 9; object-fit: cover; border-radius: 6px; background: var(--surface); flex: none; }
  .meta { display: flex; flex-direction: column; gap: 0.2rem; min-width: 0; }
</style>
```

- [ ] **Step 4: Wire the Apps tab in App.svelte**

1. Add `import YouTube from './lib/YouTube.svelte';` with the other component imports, and change the `navTabs` import to include `isAppsView`:

```ts
  import { isAppsView, isLibraryView, tabForView, titleForView, type View } from './lib/navTabs';
```

2. Add a `switchApps` function next to `switchLibrary`:

```ts
  // Switching between the two Apps segments replaces the Apps entry instead of stacking more history.
  async function switchApps(next: 'toutv' | 'youtube') {
    if (view === next) return;
    if (!isAppsView(view) || nav.depth() > 1) return go(next);
    nav.saveScroll();
    view = next;
    playlist = null;
    await nav.replace(snapshot());
  }
```

3. Add the segmented control next to the Library one (after the `{#if isLibraryView(view)}` block):

```svelte
  {#if isAppsView(view)}
    <div class="segmented" role="tablist" aria-label="Apps">
      <button type="button" role="tab" aria-selected={view === 'toutv'} class:primary={view === 'toutv'} onclick={() => switchApps('toutv')}>TOU.TV</button>
      <button type="button" role="tab" aria-selected={view === 'youtube'} class:primary={view === 'youtube'} onclick={() => switchApps('youtube')}>YouTube</button>
    </div>
  {/if}
```

4. In the view dispatch add, after the `toutv` branch:

```svelte
  {:else if view === 'youtube'}
    <YouTube {tvDown} />
```

- [ ] **Step 5: Run the tests and check**

Run: `npm --prefix frontend test -- YouTube.test.ts && npm --prefix frontend run check`
Expected: the YouTube test passes; svelte-check clean.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/YouTube.svelte frontend/src/lib/YouTube.test.ts frontend/src/App.svelte
git commit -m "feat(youtube): add YouTube search tab"
```

---

### Task 5: Deploy secret + docs (user action — no agent secret handling)

**Files:**
- Modify: `.github/workflows/deploy-backend.yml`
- Modify: `deploy/README.md`
- Modify: `.env.example`

- [ ] **Step 1: Add the secret to the deploy pipeline** — in `.github/workflows/deploy-backend.yml`, extend the `--set-secrets` line's list with `,YOUTUBE_API_KEY=youtube-key:latest` (before the closing `:latest` of the existing last item):

```text
--set-secrets TURSO_AUTH_TOKEN=turso-token:latest,DEEPSEEK_API_KEY=deepseek-key:latest,TMDB_API_KEY=tmdb-key:latest,TVHUB_API_TOKEN=app-token:latest,YOUTUBE_API_KEY=youtube-key:latest
```

- [ ] **Step 2: Document the secret** — in `deploy/README.md`, in the one-time setup block add `secret youtube-key` to the secret list (and to the IAM `for s in ...` list), and add the mapping line `youtube-key` → `YOUTUBE_API_KEY`. Also update both `--set-secrets` invocations to match Step 1.

- [ ] **Step 3: Document the env var** — in `.env.example`, after `TMDB_API_KEY=` add:

```text
# YouTube Data API v3 key for searching YouTube from the TV.
YOUTUBE_API_KEY=
```

- [ ] **Step 4: Commit**

```bash
git add .github/workflows/deploy-backend.yml deploy/README.md .env.example
git commit -m "docs(youtube): add YOUTUBE_API_KEY secret to deploy config"
```

- [ ] **Step 5: Hand off the secret creation to the user** — do **not** run these. Tell the user to run, in Cloud Shell:

```bash
secret() { read -rsp "$1: " v; echo; printf '%s' "$v" | gcloud secrets create "$1" --data-file=-; unset v; }
secret youtube-key
PN=$(gcloud projects describe $PROJECT --format='value(projectNumber)')
gcloud secrets add-iam-policy-binding youtube-key --member=serviceAccount:$PN-compute@developer.gserviceaccount.com --role=roles/secretmanager.secretAccessor
```

(The user pastes their YouTube Data API v3 key at the silent prompt.)

---

## Verification checklist (run once, at the end, after all tasks)

1. Backend: `uv run pytest -q` — full suite green (new `test_youtube.py`, `test_youtube_hub.py` included).
2. Frontend: `npm --prefix frontend run check && npm --prefix frontend test` — type-check and tests green.
3. Manual, on the real TV (requires the user's `YOUTUBE_API_KEY` set and YouTube subscribed): run `uv run tvhub serve`, open the app, tap **Apps**, switch to **YouTube**, search, tap a video; YouTube opens the picker, the user picks a profile, the video plays. Verify the same flow in the Android emulator via `pwsh frontend/scripts/emulator.ps1`.
