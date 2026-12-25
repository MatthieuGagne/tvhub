# Phone Media Controls Implementation Plan (#171)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** While the TV plays anything, the phone shows a system media card (quick settings + lock screen) with title, backdrop/poster/app icon, play/pause, back/forward, a display-only progress bar and TV volume on the phone's buttons, and it keeps working after tvhub is closed.

**Architecture:** The backend lazily stores each film's TMDB backdrop and returns it on session rows. The Svelte app, after each foreground poll, calls a new Capacitor plugin (`MediaControls.sync(ip, media)` and `update(session)`). The plugin starts a native foreground service that polls the Roku over ECP every 2 s, turns each poll into card contents with a pure `CardState`, and publishes them through a remote-playback `MediaSessionCompat` and a `MediaStyle` notification. The card's buttons and the volume keys send ECP keypresses from Java.

**Tech Stack:** Python/FastAPI/SQLite (`src/tvhub`, pytest), Svelte 5 + TypeScript (`frontend/src`, vitest, svelte-check), Capacitor 9 Android app in Java (`frontend/android`, JUnit 4, `androidx.media`).

**Spec:** `docs/superpowers/specs/2026-12-24-phone-media-controls-design.md`. Read it with this plan.

## Global Constraints

- **Card trigger:** the card shows while the Roku reports `play`, `pause` or `buffer` in any non-home app. Title = matched film, else the Roku app name.
- **Matching:** matched means the open session's `channel_id` equals the active Roku app id, the same rule as `deriveNow` in `frontend/src/lib/nowPlaying.ts`.
- **Artwork order:** matched → `backdrop_url`, else `poster_url`, else the Roku app icon. Not matched → the Roku app icon.
- **Ad rule:** matched, and duration > 0, and duration < runtime_s / 2. Then subtitle = `Ad` and no progress.
- **Keys:** Play/Pause → `Play`, Back → `InstantReplay`, Forward → `Fwd`, volume → `VolumeUp`/`VolumeDown`.
- **Lifecycle:** stop on standby (`power-mode` ≠ `PowerOn`), on ECP 403, after 30 s unreachable, and after 2 min without media. Poll every 2 s, and again 300 ms after a keypress.
- **Dismiss:** a static `dismissed` flag. It is set by the notification's delete intent and cleared by `sync(media=false)` or by the activity resuming. While it is set, `sync(media=true)` does nothing.
- **Service:** `foregroundServiceType="mediaPlayback"`, `START_NOT_STICKY`, `stopWithTask="false"`. No `POST_NOTIFICATIONS` prompt.
- **Backdrop storage:** `film.backdrop_url`: `NULL` = not fetched, `''` = TMDB has none. API rows return `NULLIF(backdrop_url, '')`. TMDB size `w780`.
- **Process rules:**
  - No backend token in native code.
  - Work in a worktree at `.worktrees/feat/phone-media-controls` (branch `feat/phone-media-controls`), created with `git worktree add`.
  - Task 6 (emulator with the app token) is run only by the main session, never a subagent (global rule: `emulator.ps1` injects the token).
- **Checks:**
  - Backend: `uv run pytest`.
  - Frontend (`frontend/`): `npm run check`, `npm test`.
  - Android: from `frontend/android`, `pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest"` and `pwsh -NoProfile -Command "./gradlew.bat assembleDebug"`.

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `src/tvhub/tmdb.py` | modify | `BACKDROP_BASE_URL`, `backdrop_url()`, `TmdbDetails.backdrop_url` |
| `src/tvhub/db.py` | modify | `film.backdrop_url` column, migration v14 |
| `src/tvhub/library.py` | modify | `_SESSION_SELECT` returns `backdrop_url`; `set_film_backdrop` |
| `src/tvhub/core.py` | modify | `Hub._lazy_backdrop`, used by `current_sessions` |
| `tests/test_tmdb.py`, `tests/test_migration.py`, `tests/test_core.py` | modify | backend tests |
| `frontend/src/lib/api.ts` | modify | `Session.backdrop_url` |
| `frontend/src/lib/mediaControls.ts` | create | plugin wrapper + pure `cardSession` |
| `frontend/src/lib/mediaControls.test.ts` | create | vitest for `cardSession` |
| `frontend/src/lib/tv.ts` | modify | `tv.currentIp()` |
| `frontend/src/lib/nowPlayingStore.svelte.ts` | modify | call `syncMediaControls` / `updateMediaControls` |
| `frontend/src/App.svelte` | modify | `openNowPlaying` listener → Now Playing tab |
| `frontend/src/lib/nowPlaying.test.ts`, `tv.test.ts`, `nowPlayingStore.test.ts` | modify | fixtures/mocks for the new field and calls |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/CardState.java` | create | pure card + lifecycle rules |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/EcpClient.java` | create | Roku ECP polling, keypress, artwork bytes |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MediaControlsService.java` | create | foreground service, MediaSession, notification |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MediaControlsPlugin.java` | create | JS bridge, dismissed flag, open-Now-Playing event |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MainActivity.java` | modify | register the plugin |
| `frontend/android/app/src/main/AndroidManifest.xml` | modify | service + FGS permissions |
| `frontend/android/variables.gradle`, `frontend/android/app/build.gradle` | modify | `androidx.media:media` |
| `frontend/android/app/src/test/java/ca/matthieugagne/tvhub/CardStateTest.java`, `EcpClientTest.java` | create | JUnit |

---

### Task 0: Worktree and toolchain

- [ ] **Step 1: Create the worktree**

```bash
git worktree add .worktrees/feat/phone-media-controls -b feat/phone-media-controls
cd .worktrees/feat/phone-media-controls
```

- [ ] **Step 2: Install and sync so Gradle can build**

```bash
uv sync
cd frontend && npm ci && npm run build && npx cap sync android && cd ..
```

Expected: `npx cap sync android` ends with "Sync finished".

- [ ] **Step 3: Baseline checks are green**

```bash
uv run pytest -q
cd frontend && npm run check && npm test && cd ..
cd frontend/android && pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest" && cd ../..
```

Expected: all pass. Record any pre-existing failure and do not fix it.

---

### Task 1: Backend: lazy TMDB backdrops on session rows

**Files:**
- Modify: `src/tvhub/tmdb.py` (constants at line 17, `TmdbDetails` at ~89, `poster_url` at ~108, `details()` at ~185)
- Modify: `src/tvhub/db.py` (`SCHEMA` film table at line 11, `SCHEMA_VERSION` at ~198, migrations at ~345-380)
- Modify: `src/tvhub/library.py` (`_SESSION_SELECT` at line 22)
- Modify: `src/tvhub/core.py` (`current_sessions` at ~442)
- Test: `tests/test_tmdb.py`, `tests/test_migration.py`, `tests/test_core.py`

**Interfaces:**
- Produces: every session dict (`/api/sessions/current` `open` and `continue_watching`, `/api/sessions/{id}`) has `backdrop_url: str | None`.

- [ ] **Step 1: Write the failing tests**

Append to `tests/test_tmdb.py`:

```python
def test_details_builds_backdrop_url_from_backdrop_path() -> None:
    tmdb = client({"/3/movie/78": {"id": 78, "title": "Blade Runner", "backdrop_path": "/bg78.jpg"}})
    assert tmdb.details(78).backdrop_url == "https://image.tmdb.org/t/p/w780/bg78.jpg"


def test_details_without_backdrop_path() -> None:
    tmdb = client({"/3/movie/78": {"id": 78, "title": "Blade Runner"}})
    assert tmdb.details(78).backdrop_url is None
```

Append to `tests/test_migration.py`:

```python
def test_migrate_v14_adds_film_backdrop(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "t.db")
    conn.execute("ALTER TABLE film DROP COLUMN backdrop_url")
    conn.execute("UPDATE schema_version SET version = 13")
    conn.commit()
    conn.close()
    conn = db.connect(tmp_path / "t.db")
    assert "backdrop_url" in {r[1] for r in conn.execute("PRAGMA table_info(film)")}
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == 14
```

Append to `tests/test_core.py`, next to the other `current_sessions` tests, after `tmdb_hub`:

```python
TMDB_BACKDROP = "https://image.tmdb.org/t/p/w780/notld-backdrop.jpg"


def with_backdrop(hub: Hub) -> None:
    hub.tmdb.movies[SEED_TMDB] = replace(hub.tmdb.movies[SEED_TMDB], backdrop_url=TMDB_BACKDROP)


def test_current_sessions_fetches_backdrop_once(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.play(film_id(hub), "tubi", "open")
    hub.tmdb.calls.clear()
    assert hub.current_sessions()["open"]["backdrop_url"] == TMDB_BACKDROP
    assert hub.current_sessions()["open"]["backdrop_url"] == TMDB_BACKDROP
    assert hub.tmdb.calls == ["details"]


def test_current_sessions_remembers_film_without_backdrop(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)  # the stub film has a poster and no backdrop
    hub.play(film_id(hub), "tubi", "open")
    hub.tmdb.calls.clear()
    assert hub.current_sessions()["open"]["backdrop_url"] is None
    assert hub.current_sessions()["open"]["backdrop_url"] is None
    assert hub.tmdb.calls == ["details"]


def test_current_sessions_retries_backdrop_after_tmdb_error(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.play(film_id(hub), "tubi", "open")
    hub.tmdb.fail = True
    assert hub.current_sessions()["open"]["backdrop_url"] is None
    hub.tmdb.fail = False
    assert hub.current_sessions()["open"]["backdrop_url"] == TMDB_BACKDROP
```

- [ ] **Step 2: Run them to see them fail**

Run: `uv run pytest tests/test_tmdb.py tests/test_migration.py tests/test_core.py -k "backdrop" -q`
Expected: FAIL. There is no `backdrop_url` attribute on `TmdbDetails`, the DROP COLUMN fails on a missing column, and the session dicts have no `backdrop_url` key.

- [ ] **Step 3: TMDB field**

In `src/tvhub/tmdb.py`, below `POSTER_BASE_URL`:

```python
BACKDROP_BASE_URL = "https://image.tmdb.org/t/p/w780"
```

Add a last field to `TmdbDetails`:

```python
    backdrop_url: str | None = None
```

Below `def poster_url(...)`:

```python
def backdrop_url(backdrop_path: str | None) -> str | None:
    return BACKDROP_BASE_URL + backdrop_path if backdrop_path else None
```

In `Tmdb.details`, add to the `TmdbDetails(...)` call:

```python
            backdrop_url=backdrop_url(raw.get("backdrop_path")),
```

- [ ] **Step 4: Schema + migration v14**

In `src/tvhub/db.py` `SCHEMA`, the film table becomes:

```sql
CREATE TABLE IF NOT EXISTS film (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    year INTEGER,
    poster_url TEXT,
    backdrop_url TEXT,
    runtime INTEGER,
    director TEXT,
    tmdb_id INTEGER UNIQUE,
    justwatch_id TEXT UNIQUE,
    letterboxd_slug TEXT UNIQUE,
    fetched_at TEXT NOT NULL
);
```

Set `SCHEMA_VERSION = 14`. Add after `_migrate_v13`:

```python
def _migrate_v14(conn: Any) -> None:
    """Add the film's TMDB backdrop: NULL until fetched, '' when TMDB has none (#171)."""
    # SCHEMA's CREATE TABLE already has the column on databases created by this version's code.
    if not any(r[1] == "backdrop_url" for r in conn.execute("PRAGMA table_info(film)").fetchall()):
        conn.execute("ALTER TABLE film ADD COLUMN backdrop_url TEXT")
    conn.execute("UPDATE schema_version SET version = 14")
```

Add `14: _migrate_v14,` to `MIGRATIONS`.

- [ ] **Step 5: Library**

In `src/tvhub/library.py`:

```python
_SESSION_SELECT = (
    "SELECT s.*, f.title, f.year, f.runtime, f.poster_url, NULLIF(f.backdrop_url, '') AS backdrop_url,"
    " f.letterboxd_slug FROM play_session s JOIN film f ON f.id = s.film_id"
)
```

Add next to `get_film`:

```python
def set_film_backdrop(conn: sqlite3.Connection, film_id: int, url: str) -> None:
    """Store the film's TMDB backdrop URL; '' records that TMDB has none."""
    conn.execute("UPDATE film SET backdrop_url = ? WHERE id = ?", (url, film_id))
```

- [ ] **Step 6: Hub**

In `src/tvhub/core.py`, change the last line of `current_sessions` to:

```python
        if open_session is not None and open_session["backdrop_url"] is None:
            open_session["backdrop_url"] = self._lazy_backdrop(open_session["film_id"])
        return {"open": open_session, "continue_watching": [dict(r) for r in keep]}
```

Add right after `current_sessions`:

```python
    def _lazy_backdrop(self, film_id: int) -> str | None:
        """The film's backdrop, fetched from TMDB the first time it is the open session (#171).

        The TMDB call runs outside any DB transaction. '' is stored when TMDB has no backdrop so it is
        never asked again; a TMDB error stores nothing, so the next refresh retries.
        """
        with self._db() as conn:
            film = library.get_film(conn, film_id)
        if film is None or film["tmdb_id"] is None:
            return None
        if film["backdrop_url"] is not None:
            return film["backdrop_url"] or None
        try:
            url = self.tmdb.details(film["tmdb_id"]).backdrop_url or ""
        except TmdbError as e:
            log.info("backdrop for film %s: %s", film_id, e)
            return None
        with self._db() as conn:
            library.set_film_backdrop(conn, film_id, url)
        return url or None
```

- [ ] **Step 7: Run the tests**

Run: `uv run pytest tests/test_tmdb.py tests/test_migration.py tests/test_core.py tests/test_api.py -q`
Expected: PASS. Existing assertions that compare whole session dicts (`hub.session(id)`) still pass, because both sides gain the same key.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/tmdb.py src/tvhub/db.py src/tvhub/library.py src/tvhub/core.py tests/test_tmdb.py tests/test_migration.py tests/test_core.py
git commit -m "feat(backend): lazily store TMDB backdrops for the open session (#171)"
```

---

### Task 2: App side: plugin wrapper, store wiring, open-Now-Playing

**Files:**
- Modify: `frontend/src/lib/api.ts` (`Session` at ~78)
- Create: `frontend/src/lib/mediaControls.ts`, `frontend/src/lib/mediaControls.test.ts`
- Modify: `frontend/src/lib/tv.ts` (the `tv` object)
- Modify: `frontend/src/lib/nowPlayingStore.svelte.ts` (`pollTv`, `refreshSessions`)
- Modify: `frontend/src/App.svelte` (`onMount` at ~198)
- Modify: `frontend/src/lib/nowPlaying.test.ts`, `frontend/src/lib/tv.test.ts`, `frontend/src/lib/nowPlayingStore.test.ts`

**Interfaces:**
- Consumes: `Session.backdrop_url` from Task 1.
- Produces: calls to the native plugin `MediaControls`, implemented in Task 5:
  - `sync({ ip: string | null, media: boolean })`
  - `update({ session: CardSession })`, where `CardSession` = `{title: string, year: number | null, poster_url: string | null, backdrop_url: string | null, channel_id: string | null, runtime: number | null} | null`
  - event `openNowPlaying` (no data)

- [ ] **Step 1: Write the failing test**

Create `frontend/src/lib/mediaControls.test.ts`:

```ts
import { describe, expect, it, vi } from 'vitest';

vi.mock('@capacitor/core', () => ({ registerPlugin: () => ({}) }));
vi.mock('./platform', () => ({ isNative: () => false }));

import type { OpenSession } from './api';
import { cardSession } from './mediaControls';

const open: OpenSession = {
  id: 3,
  film_id: 7,
  service_id: 'tubi',
  plan: 'open',
  status: 'playing',
  started_at: '2026-12-24T19:00:00+00:00',
  last_position_s: 60,
  duration_s: 5400,
  launch_check: 'ok',
  manual: 0,
  title: 'Heat',
  poster_url: 'https://image.tmdb.org/t/p/w342/heat.jpg',
  backdrop_url: 'https://image.tmdb.org/t/p/w780/heat-bg.jpg',
  year: 1995,
  runtime: 170,
  channel_id: '41468',
  library: { my_entry: null, playlists: ['Watchlist'] },
};

describe('cardSession', () => {
  it('sends only what the card needs over the bridge', () => {
    expect(cardSession(open)).toEqual({
      title: 'Heat',
      year: 1995,
      poster_url: 'https://image.tmdb.org/t/p/w342/heat.jpg',
      backdrop_url: 'https://image.tmdb.org/t/p/w780/heat-bg.jpg',
      channel_id: '41468',
      runtime: 170,
    });
  });

  it('is null when no session is open', () => {
    expect(cardSession(null)).toBeNull();
  });
});
```

- [ ] **Step 2: Run it to see it fail**

Run: `cd frontend && npx vitest run src/lib/mediaControls.test.ts`
Expected: FAIL. The module `./mediaControls` doesn't exist.

- [ ] **Step 3: `Session.backdrop_url`**

In `frontend/src/lib/api.ts`, add to `Session` after `poster_url`:

```ts
  /** TMDB backdrop (w780); null when not fetched yet or TMDB has none. */
  backdrop_url: string | null;
```

- [ ] **Step 4: `mediaControls.ts`**

Create `frontend/src/lib/mediaControls.ts`:

```ts
import { registerPlugin, type PluginListenerHandle } from '@capacitor/core';
import type { Session } from './api';
import { isNative } from './platform';

/** What the phone's media card needs from the open session (#171); null when nothing is open. */
export type CardSession = Pick<Session, 'title' | 'year' | 'poster_url' | 'backdrop_url' | 'channel_id' | 'runtime'> | null;

interface MediaControlsPlugin {
  sync(options: { ip: string | null; media: boolean }): Promise<void>;
  update(options: { session: CardSession }): Promise<void>;
  addListener(event: 'openNowPlaying', fn: () => void): Promise<PluginListenerHandle>;
}

const MediaControls = registerPlugin<MediaControlsPlugin>('MediaControls');

export function cardSession(open: Session | null): CardSession {
  if (open === null) return null;
  const { title, year, poster_url, backdrop_url, channel_id, runtime } = open;
  return { title, year, poster_url, backdrop_url, channel_id, runtime };
}

/** Android app only, after each foreground TV poll: starts the card while the TV plays media. */
export function syncMediaControls(ip: string | null, media: boolean): void {
  if (isNative()) MediaControls.sync({ ip, media }).catch(() => {});
}

/** Android app only, after each session refresh: the film the card names when it matches. */
export function updateMediaControls(open: Session | null): void {
  if (isNative()) MediaControls.update({ session: cardSession(open) }).catch(() => {});
}

/** Android app only: the user tapped the card. Delivered even when the tap cold-started the app. */
export function listenOpenNowPlaying(fn: () => void): Promise<PluginListenerHandle> {
  return MediaControls.addListener('openNowPlaying', fn);
}
```

- [ ] **Step 5: `tv.currentIp()`**

In `frontend/src/lib/tv.ts`, add to the `tv` object, right after `canWake()`:

```ts
  /** The chosen TV's cached IP, as last resolved by a poll; null before the first one. */
  currentIp(): string | null {
    return currentDevice()?.ip ?? null;
  },
```

- [ ] **Step 6: Store wiring**

In `frontend/src/lib/nowPlayingStore.svelte.ts`, add the import:

```ts
import { syncMediaControls, updateMediaControls } from './mediaControls';
```

At the end of `pollTv()`, after `this.#writeProgress();`:

```ts
    if (isNative()) syncMediaControls(tv.currentIp(), this.view.media);
```

In `refreshSessions()`, after `this.sessionsError = null;`:

```ts
      updateMediaControls(this.sessions.open);
```

- [ ] **Step 7: App listener**

In `frontend/src/App.svelte`, add `listenOpenNowPlaying` to the imports:

```ts
  import { listenOpenNowPlaying } from './lib/mediaControls';
```

In `onMount`, after the `const volume = ...` line:

```ts
    const openNowPlaying = isNative() ? listenOpenNowPlaying(() => void go('nowplaying')) : null;
```

In its cleanup, after `void volume?.then((h) => h.remove());`:

```ts
      void openNowPlaying?.then((h) => h.remove());
```

- [ ] **Step 8: Fix fixtures and mocks**

- Add `backdrop_url: null,` after `poster_url: null,` in the `session()` fixture of `frontend/src/lib/nowPlaying.test.ts`, and in every full `Session` literal in `frontend/src/lib/tv.test.ts`. Find them with `rg -n "launch_check" frontend/src/lib/tv.test.ts`.
- In `frontend/src/lib/nowPlayingStore.test.ts`, extend the tv mock to `{ status: vi.fn(), nowPlaying: vi.fn(), currentIp: vi.fn(() => null) }`. Add `vi.mock('./mediaControls', () => ({ syncMediaControls: vi.fn(), updateMediaControls: vi.fn() }));` next to the other mocks.

- [ ] **Step 9: Run the checks**

Run: `cd frontend && npm run check && npm test`
Expected: 0 svelte-check errors and all vitest suites pass. If svelte-check reports another `Session` literal missing `backdrop_url`, add `backdrop_url: null` there.

- [ ] **Step 10: Commit**

```bash
git add frontend/src
git commit -m "feat(app): feed the phone media card from the Now Playing poll (#171)"
```

---

### Task 3: `EcpClient`: native Roku polling

**Files:**
- Create: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/EcpClient.java`
- Create: `frontend/android/app/src/test/java/ca/matthieugagne/tvhub/EcpClientTest.java`

**Interfaces:**
- Consumes: `CardState.Poll` factories from Task 4: `tv(String appId, String appName, String state, Long positionS, Long durationS)`, `standby()`, `unreachable()`, `controlDisabled()`. Tasks 3 and 4 compile together, so write Task 4's `CardState.java` first if you run the tests before finishing both.
- Produces:
  - `EcpClient(String ip, EcpClient.Http http)`
  - `final String ip`
  - `CardState.Poll poll()`
  - `void keypress(String key)` (swallows errors)
  - `byte[] icon(String appId)` (null on failure)
  - `byte[] fetch(String url)` (null on failure)
  - `static final class UrlHttp implements Http`

- [ ] **Step 1: Write the failing test**

Create `EcpClientTest.java`:

```java
package ca.matthieugagne.tvhub;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;
import org.junit.Test;

public class EcpClientTest {

    /** Answers by path suffix; a missing path is a network failure. */
    static final class FakeHttp implements EcpClient.Http {
        final Map<String, EcpClient.Response> routes = new HashMap<>();
        final java.util.List<String> posts = new java.util.ArrayList<>();

        FakeHttp on(String path, int status, String body) {
            routes.put(path, new EcpClient.Response(status, body.getBytes(StandardCharsets.UTF_8)));
            return this;
        }

        @Override public EcpClient.Response get(String url, int timeoutMs) throws IOException {
            for (Map.Entry<String, EcpClient.Response> e : routes.entrySet()) {
                if (url.endsWith(e.getKey())) return e.getValue();
            }
            throw new IOException("unreachable: " + url);
        }

        @Override public EcpClient.Response post(String url, int timeoutMs) {
            posts.add(url);
            return new EcpClient.Response(200, new byte[0]);
        }
    }

    private static final String ON = "<device-info><power-mode>PowerOn</power-mode></device-info>";

    @Test public void playingAppWithPositionAndDuration() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200, "<active-app><app id=\"13\" type=\"appl\">Prime Video</app></active-app>")
            .on("/query/media-player", 200,
                "<player error=\"false\" state=\"play\"><position>61500 ms</position><duration>5400000 ms</duration></player>");
        CardState.Poll p = new EcpClient("10.0.0.5", http).poll();
        assertEquals(CardState.Poll.Kind.TV, p.kind);
        assertEquals("13", p.appId);
        assertEquals("Prime Video", p.appName);
        assertEquals("play", p.state);
        assertEquals(Long.valueOf(61), p.positionS);
        assertEquals(Long.valueOf(5400), p.durationS);
    }

    @Test public void homeScreenHasNoApp() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200,
                "<active-app>\n\t<app id=\"562859\" type=\"home\" version=\"26.40.12\">Roku Dynamic Menu</app>\n</active-app>")
            .on("/query/media-player", 200, "<player error=\"false\" state=\"close\"></player>");
        CardState.Poll p = new EcpClient("10.0.0.5", http).poll();
        assertEquals(CardState.Poll.Kind.TV, p.kind);
        assertNull(p.appId);
        assertEquals("close", p.state);
        assertNull(p.positionS);
    }

    @Test public void appWithoutIdIsHome() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, ON)
            .on("/query/active-app", 200, "<active-app><app>Roku</app></active-app>")
            .on("/query/media-player", 200, "<player error=\"false\" state=\"close\"></player>");
        assertNull(new EcpClient("10.0.0.5", http).poll().appId);
    }

    @Test public void standbyWhenPowerModeIsNotPowerOn() {
        FakeHttp http = new FakeHttp()
            .on("/query/device-info", 200, "<device-info><power-mode>DisplayOff</power-mode></device-info>");
        assertEquals(CardState.Poll.Kind.STANDBY, new EcpClient("10.0.0.5", http).poll().kind);
    }

    @Test public void forbiddenIsControlDisabled() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 403, "");
        assertEquals(CardState.Poll.Kind.CONTROL_DISABLED, new EcpClient("10.0.0.5", http).poll().kind);
    }

    @Test public void networkFailureIsUnreachable() {
        assertEquals(CardState.Poll.Kind.UNREACHABLE, new EcpClient("10.0.0.5", new FakeHttp()).poll().kind);
    }

    @Test public void invalidXmlIsUnreachable() {
        FakeHttp http = new FakeHttp().on("/query/device-info", 200, "<html>");
        assertEquals(CardState.Poll.Kind.UNREACHABLE, new EcpClient("10.0.0.5", http).poll().kind);
    }

    @Test public void keypressPostsTheKey() {
        FakeHttp http = new FakeHttp();
        new EcpClient("10.0.0.5", http).keypress("InstantReplay");
        assertEquals("http://10.0.0.5:8060/keypress/InstantReplay", http.posts.get(0));
    }
}
```

- [ ] **Step 2: Write `EcpClient.java`**

```java
package ca.matthieugagne.tvhub;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import javax.xml.parsers.DocumentBuilderFactory;
import org.w3c.dom.Element;
import org.w3c.dom.NodeList;

/** Minimal Roku ECP client for the media card; mirrors src/lib/roku.ts (activeApp, mediaPlayer, power mode). */
final class EcpClient {

    static final int PORT = 8060;
    static final int TIMEOUT_MS = 2000;
    static final int ARTWORK_TIMEOUT_MS = 5000;

    interface Http {
        Response get(String url, int timeoutMs) throws IOException;
        Response post(String url, int timeoutMs) throws IOException;
    }

    static final class Response {
        final int status;
        final byte[] body;

        Response(int status, byte[] body) {
            this.status = status;
            this.body = body;
        }

        String text() {
            return new String(body, StandardCharsets.UTF_8);
        }
    }

    final String ip;
    private final Http http;
    private final String base;

    EcpClient(String ip, Http http) {
        this.ip = ip;
        this.http = http;
        this.base = "http://" + ip + ":" + PORT;
    }

    /** One poll: power mode first (standby keeps the network up), then the active app and media player. */
    CardState.Poll poll() {
        try {
            Response info = http.get(base + "/query/device-info", TIMEOUT_MS);
            if (info.status == 403) return CardState.Poll.controlDisabled();
            if (info.status >= 400) return CardState.Poll.unreachable();
            String mode = childText(parse(info.text()), "power-mode");
            if (mode != null && !mode.equals("PowerOn")) return CardState.Poll.standby();
            Response app = http.get(base + "/query/active-app", TIMEOUT_MS);
            Response media = http.get(base + "/query/media-player", TIMEOUT_MS);
            if (app.status == 403 || media.status == 403) return CardState.Poll.controlDisabled();
            if (app.status >= 400 || media.status >= 400) return CardState.Poll.unreachable();
            return parseTv(app.text(), media.text());
        } catch (IOException | RuntimeException e) {
            return CardState.Poll.unreachable();
        }
    }

    /** Best effort: a failed press shows up on the next poll. */
    void keypress(String key) {
        try {
            http.post(base + "/keypress/" + key, TIMEOUT_MS);
        } catch (IOException ignored) {
            // the next poll shows the real state
        }
    }

    byte[] icon(String appId) {
        return fetch(base + "/query/icon/" + appId);
    }

    byte[] fetch(String url) {
        try {
            Response r = http.get(url, ARTWORK_TIMEOUT_MS);
            return r.status == 200 && r.body.length > 0 ? r.body : null;
        } catch (IOException e) {
            return null;
        }
    }

    static CardState.Poll parseTv(String activeAppXml, String mediaPlayerXml) {
        NodeList apps = parse(activeAppXml).getElementsByTagName("app");
        Element app = apps.getLength() == 0 ? null : (Element) apps.item(0);
        String id = app == null ? "" : app.getAttribute("id");
        boolean home = id.isEmpty() || "home".equals(app.getAttribute("type"));
        Element player = parse(mediaPlayerXml);
        String state = player.getAttribute("state");
        return CardState.Poll.tv(
            home ? null : id,
            home ? null : app.getTextContent().trim(),
            state.isEmpty() ? "none" : state,
            seconds(childText(player, "position")),
            seconds(childText(player, "duration")));
    }

    private static Element parse(String xml) {
        try {
            return DocumentBuilderFactory.newInstance().newDocumentBuilder()
                .parse(new ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)))
                .getDocumentElement();
        } catch (Exception e) {
            throw new IllegalArgumentException("invalid ECP XML", e);
        }
    }

    private static String childText(Element root, String tag) {
        NodeList nodes = root.getElementsByTagName(tag);
        return nodes.getLength() == 0 ? null : nodes.item(0).getTextContent().trim();
    }

    /** "61500 ms" → 61. */
    static Long seconds(String text) {
        if (text == null) return null;
        int end = 0;
        while (end < text.length() && Character.isDigit(text.charAt(end))) end++;
        return end == 0 ? null : Long.parseLong(text.substring(0, end)) / 1000;
    }

    /** HttpURLConnection; Roku ECP is plain HTTP on the LAN (network_security_config allows cleartext). */
    static final class UrlHttp implements Http {
        @Override public Response get(String url, int timeoutMs) throws IOException {
            return send("GET", url, timeoutMs);
        }

        @Override public Response post(String url, int timeoutMs) throws IOException {
            return send("POST", url, timeoutMs);
        }

        private static Response send(String method, String url, int timeoutMs) throws IOException {
            HttpURLConnection conn = (HttpURLConnection) new URL(url).openConnection();
            try {
                conn.setRequestMethod(method);
                conn.setConnectTimeout(timeoutMs);
                conn.setReadTimeout(timeoutMs);
                if (method.equals("POST")) {
                    conn.setDoOutput(true);
                    conn.getOutputStream().close();
                }
                int status = conn.getResponseCode();
                InputStream in = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
                return new Response(status, in == null ? new byte[0] : readAll(in));
            } finally {
                conn.disconnect();
            }
        }

        private static byte[] readAll(InputStream in) throws IOException {
            try (InputStream s = in; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
                byte[] buf = new byte[8192];
                for (int n; (n = s.read(buf)) > 0; ) out.write(buf, 0, n);
                return out.toByteArray();
            }
        }
    }
}
```

- [ ] **Step 3: Run the tests** (after Task 4's `CardState.java` exists)

Run: `cd frontend/android && pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest --tests 'ca.matthieugagne.tvhub.EcpClientTest'"`
Expected: PASS (8 tests).

- [ ] **Step 4: Commit** (together with Task 4 if done back to back)

```bash
git add frontend/android/app/src/main/java/ca/matthieugagne/tvhub/EcpClient.java frontend/android/app/src/test/java/ca/matthieugagne/tvhub/EcpClientTest.java
git commit -m "feat(android): ECP client for the media card (#171)"
```

---

### Task 4: `CardState`: card contents and lifecycle rules

**Files:**
- Create: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/CardState.java`
- Create: `frontend/android/app/src/test/java/ca/matthieugagne/tvhub/CardStateTest.java`

**Interfaces:**
- Produces:
  - `CardState(long startMs)`
  - `Decision next(Poll p, Session s, long nowMs)`, where `Decision.kind` ∈ {`SHOW`, `KEEP`, `STOP`} and `Decision.card` is non-null only for `SHOW`
  - `Session(String title, Integer year, String posterUrl, String backdropUrl, String channelId, Integer runtimeMin)`
  - `Card` fields `title, subtitle, play, positionS, durationS, artworkUrl, iconAppId`, with value `equals`
  - `enum Play { PLAYING, PAUSED, BUFFERING }`
  - `Poll` as used by Task 3

- [ ] **Step 1: Write the failing test**

Create `CardStateTest.java`:

```java
package ca.matthieugagne.tvhub;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

import org.junit.Test;

public class CardStateTest {

    private static final String TUBI = "41468";
    private static final CardState.Session HEAT = new CardState.Session(
        "Heat", 1995, "https://img/poster.jpg", "https://img/backdrop.jpg", TUBI, 170);

    private static CardState.Poll playing(String appId, Long pos, Long dur) {
        return CardState.Poll.tv(appId, "Tubi", "play", pos, dur);
    }

    private static CardState.Card shown(CardState.Decision d) {
        assertEquals(CardState.Decision.Kind.SHOW, d.kind);
        return d.card;
    }

    @Test public void matchedShowsFilmWithBackdrop() {
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 600L, 10_200L), HEAT, 1000));
        assertEquals("Heat", c.title);
        assertEquals("1995 \u00b7 Tubi", c.subtitle);
        assertEquals(CardState.Play.PLAYING, c.play);
        assertEquals(Long.valueOf(600), c.positionS);
        assertEquals(Long.valueOf(10_200), c.durationS);
        assertEquals("https://img/backdrop.jpg", c.artworkUrl);
        assertNull(c.iconAppId);
    }

    @Test public void matchedWithoutBackdropUsesPoster() {
        CardState.Session s = new CardState.Session("Heat", 1995, "https://img/poster.jpg", null, TUBI, 170);
        assertEquals("https://img/poster.jpg", shown(new CardState(0).next(playing(TUBI, 1L, 2L), s, 1)).artworkUrl);
    }

    @Test public void matchedWithoutAnyArtworkUsesAppIcon() {
        CardState.Session s = new CardState.Session("Heat", null, null, null, TUBI, null);
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 1L, 2L), s, 1));
        assertNull(c.artworkUrl);
        assertEquals(TUBI, c.iconAppId);
        assertEquals("Tubi", c.subtitle);
    }

    @Test public void unmatchedShowsAppNameAndIcon() {
        CardState.Card c = shown(new CardState(0).next(CardState.Poll.tv("12", "Netflix", "pause", 5L, 50L), HEAT, 1));
        assertEquals("Netflix", c.title);
        assertEquals("On the TV", c.subtitle);
        assertEquals(CardState.Play.PAUSED, c.play);
        assertNull(c.artworkUrl);
        assertEquals("12", c.iconAppId);
    }

    @Test public void noSessionIsUnmatched() {
        assertEquals("Tubi", shown(new CardState(0).next(playing(TUBI, 1L, 2L), null, 1)).title);
    }

    @Test public void adHidesProgress() {
        // 170 min film = 10 200 s; a 30 s stream is far shorter: an ad
        CardState.Card c = shown(new CardState(0).next(playing(TUBI, 10L, 30L), HEAT, 1));
        assertEquals("Ad", c.subtitle);
        assertNull(c.positionS);
        assertNull(c.durationS);
    }

    @Test public void bufferingState() {
        CardState.Card c = shown(new CardState(0).next(CardState.Poll.tv(TUBI, "Tubi", "buffer", null, null), HEAT, 1));
        assertEquals(CardState.Play.BUFFERING, c.play);
    }

    @Test public void homeScreenLingersTwoMinutesThenStops() {
        CardState s = new CardState(0);
        shown(s.next(playing(TUBI, 1L, 2L), HEAT, 1000));
        CardState.Poll home = CardState.Poll.tv(null, null, "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, HEAT, 1000 + CardState.LINGER_MS - 1).kind);
        assertEquals(CardState.Decision.Kind.STOP, s.next(home, HEAT, 1000 + CardState.LINGER_MS).kind);
    }

    @Test public void mediaAgainWithinLingerRestartsTheClock() {
        CardState s = new CardState(0);
        CardState.Poll home = CardState.Poll.tv(null, null, "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, null, 100_000).kind);
        shown(s.next(playing(TUBI, 1L, 2L), null, 110_000));
        assertEquals(CardState.Decision.Kind.KEEP, s.next(home, null, 110_000 + CardState.LINGER_MS - 1).kind);
    }

    @Test public void appWithoutMediaAlsoLingers() {
        CardState.Poll idle = CardState.Poll.tv("12", "Netflix", "close", null, null);
        assertEquals(CardState.Decision.Kind.KEEP, new CardState(0).next(idle, null, 1).kind);
    }

    @Test public void standbyStops() {
        assertEquals(CardState.Decision.Kind.STOP, new CardState(0).next(CardState.Poll.standby(), HEAT, 1).kind);
    }

    @Test public void controlDisabledStops() {
        assertEquals(CardState.Decision.Kind.STOP, new CardState(0).next(CardState.Poll.controlDisabled(), HEAT, 1).kind);
    }

    @Test public void unreachableKeepsThenStopsAfterThirtySeconds() {
        CardState s = new CardState(0);
        shown(s.next(playing(TUBI, 1L, 2L), HEAT, 5000));
        assertEquals(CardState.Decision.Kind.KEEP, s.next(CardState.Poll.unreachable(), HEAT, 5000 + CardState.UNREACHABLE_MS - 1).kind);
        assertEquals(CardState.Decision.Kind.STOP, s.next(CardState.Poll.unreachable(), HEAT, 5000 + CardState.UNREACHABLE_MS).kind);
    }

    @Test public void sameInputsGiveEqualCards() {
        CardState s = new CardState(0);
        assertEquals(shown(s.next(playing(TUBI, 1L, 2L), HEAT, 1)), shown(s.next(playing(TUBI, 1L, 2L), HEAT, 2)));
    }
}
```

- [ ] **Step 2: Run it to see it fail**

Run: `cd frontend/android && pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest --tests 'ca.matthieugagne.tvhub.CardStateTest'"`
Expected: FAIL to compile (`CardState` missing).

- [ ] **Step 3: Write `CardState.java`**

```java
package ca.matthieugagne.tvhub;

import java.util.Objects;

/**
 * What the phone's media card shows for one Roku poll, and when the service should stop (#171).
 * Pure Java, no Android types: unit-tested in CardStateTest. Not thread-safe: used from the service's worker thread.
 */
final class CardState {

    static final long LINGER_MS = 120_000;
    static final long UNREACHABLE_MS = 30_000;

    enum Play { PLAYING, PAUSED, BUFFERING }

    /** The open tvhub session as the app sent it (mediaControls.ts cardSession). */
    static final class Session {
        final String title;
        final Integer year;
        final String posterUrl;
        final String backdropUrl;
        final String channelId;
        final Integer runtimeMin;

        Session(String title, Integer year, String posterUrl, String backdropUrl, String channelId, Integer runtimeMin) {
            this.title = title;
            this.year = year;
            this.posterUrl = posterUrl;
            this.backdropUrl = backdropUrl;
            this.channelId = channelId;
            this.runtimeMin = runtimeMin;
        }

        /** The backdrop fits the wide card; the poster stands in when TMDB has none. */
        String artworkUrl() {
            return backdropUrl != null ? backdropUrl : posterUrl;
        }
    }

    /** One ECP poll result. */
    static final class Poll {
        enum Kind { TV, STANDBY, UNREACHABLE, CONTROL_DISABLED }

        final Kind kind;
        /** null on the Roku home screen. */
        final String appId;
        final String appName;
        final String state;
        final Long positionS;
        final Long durationS;

        private Poll(Kind kind, String appId, String appName, String state, Long positionS, Long durationS) {
            this.kind = kind;
            this.appId = appId;
            this.appName = appName;
            this.state = state;
            this.positionS = positionS;
            this.durationS = durationS;
        }

        static Poll tv(String appId, String appName, String state, Long positionS, Long durationS) {
            return new Poll(Kind.TV, appId, appName, state, positionS, durationS);
        }

        static Poll standby() { return new Poll(Kind.STANDBY, null, null, null, null, null); }

        static Poll unreachable() { return new Poll(Kind.UNREACHABLE, null, null, null, null, null); }

        static Poll controlDisabled() { return new Poll(Kind.CONTROL_DISABLED, null, null, null, null, null); }

        /** Same rule as nowPlaying.ts `media`: an active app reports play, pause or buffer. */
        boolean media() {
            return kind == Kind.TV && appId != null
                && ("play".equals(state) || "pause".equals(state) || "buffer".equals(state));
        }
    }

    static final class Card {
        final String title;
        final String subtitle;
        final Play play;
        /** null during an ad or when the TV reports none: no progress bar. */
        final Long positionS;
        final Long durationS;
        /** Backdrop or poster when matched; otherwise null and iconAppId names the Roku app icon. */
        final String artworkUrl;
        final String iconAppId;

        Card(String title, String subtitle, Play play, Long positionS, Long durationS, String artworkUrl, String iconAppId) {
            this.title = title;
            this.subtitle = subtitle;
            this.play = play;
            this.positionS = positionS;
            this.durationS = durationS;
            this.artworkUrl = artworkUrl;
            this.iconAppId = iconAppId;
        }

        @Override public boolean equals(Object o) {
            if (!(o instanceof Card)) return false;
            Card c = (Card) o;
            return Objects.equals(title, c.title) && Objects.equals(subtitle, c.subtitle) && play == c.play
                && Objects.equals(positionS, c.positionS) && Objects.equals(durationS, c.durationS)
                && Objects.equals(artworkUrl, c.artworkUrl) && Objects.equals(iconAppId, c.iconAppId);
        }

        @Override public int hashCode() {
            return Objects.hash(title, subtitle, play, positionS, durationS, artworkUrl, iconAppId);
        }
    }

    static final class Decision {
        enum Kind { SHOW, KEEP, STOP }

        static final Decision KEEP = new Decision(Kind.KEEP, null);
        static final Decision STOP = new Decision(Kind.STOP, null);

        final Kind kind;
        final Card card;

        private Decision(Kind kind, Card card) {
            this.kind = kind;
            this.card = card;
        }

        static Decision show(Card card) { return new Decision(Kind.SHOW, card); }
    }

    private long lastOkAt;
    private long lastMediaAt;

    /** The service starts because the app just saw media, so both clocks start now. */
    CardState(long startMs) {
        lastOkAt = startMs;
        lastMediaAt = startMs;
    }

    Decision next(Poll p, Session s, long nowMs) {
        switch (p.kind) {
            case STANDBY:
            case CONTROL_DISABLED:
                return Decision.STOP;
            case UNREACHABLE:
                return nowMs - lastOkAt >= UNREACHABLE_MS ? Decision.STOP : Decision.KEEP;
            default:
                break;
        }
        lastOkAt = nowMs;
        if (!p.media()) return nowMs - lastMediaAt >= LINGER_MS ? Decision.STOP : Decision.KEEP;
        lastMediaAt = nowMs;
        return Decision.show(card(p, s));
    }

    static Card card(Poll p, Session s) {
        boolean matched = s != null && s.channelId != null && s.channelId.equals(p.appId);
        Long runtimeS = matched && s.runtimeMin != null ? s.runtimeMin * 60L : null;
        boolean ad = runtimeS != null && p.durationS != null && p.durationS > 0 && p.durationS < runtimeS / 2.0;
        String subtitle;
        if (ad) subtitle = "Ad";
        else if (matched) subtitle = s.year != null ? s.year + " \u00b7 " + p.appName : p.appName;
        else subtitle = "On the TV";
        Play play = "play".equals(p.state) ? Play.PLAYING : "pause".equals(p.state) ? Play.PAUSED : Play.BUFFERING;
        String artwork = matched ? s.artworkUrl() : null;
        return new Card(
            matched ? s.title : p.appName,
            subtitle,
            play,
            ad ? null : p.positionS,
            ad ? null : p.durationS,
            artwork,
            artwork == null ? p.appId : null);
    }
}
```

- [ ] **Step 4: Run the Android unit tests**

Run: `cd frontend/android && pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest"`
Expected: PASS (CardStateTest 14, EcpClientTest 8).

- [ ] **Step 5: Commit**

```bash
git add frontend/android/app/src/main/java/ca/matthieugagne/tvhub/CardState.java frontend/android/app/src/test/java/ca/matthieugagne/tvhub/CardStateTest.java
git commit -m "feat(android): pure card and lifecycle rules for the media card (#171)"
```

---

### Task 5: Foreground service, MediaSession and plugin

**Files:**
- Create: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MediaControlsService.java`
- Create: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MediaControlsPlugin.java`
- Modify: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MainActivity.java:15-16`
- Modify: `frontend/android/app/src/main/AndroidManifest.xml`
- Modify: `frontend/android/variables.gradle`, `frontend/android/app/build.gradle:43-52`

**Interfaces:**
- Consumes: `EcpClient` (Task 3), `CardState` (Task 4), and the JS calls from Task 2 (`sync`, `update`, `openNowPlaying`).
- Produces: the visible card. Verified in Task 6.

- [ ] **Step 1: Dependency**

`frontend/android/variables.gradle`: add `androidxMediaVersion = '1.7.0'` to `ext`.

`frontend/android/app/build.gradle` `dependencies`: add

```gradle
    implementation "androidx.media:media:$rootProject.ext.androidxMediaVersion"
```

- [ ] **Step 2: Manifest**

In `AndroidManifest.xml`, inside `<application>` after `</activity>`:

```xml
        <service
            android:name=".MediaControlsService"
            android:exported="false"
            android:foregroundServiceType="mediaPlayback"
            android:stopWithTask="false" />
```

Next to the INTERNET permission:

```xml
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PLAYBACK" />
```

- [ ] **Step 3: `MediaControlsService.java`**

```java
package ca.matthieugagne.tvhub;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.support.v4.media.MediaMetadataCompat;
import android.support.v4.media.session.MediaSessionCompat;
import android.support.v4.media.session.PlaybackStateCompat;
import androidx.core.app.NotificationCompat;
import androidx.core.app.ServiceCompat;
import androidx.media.VolumeProviderCompat;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * Shows what's playing on the Roku as the system media card (quick settings, lock screen) and sends the card's
 * buttons and the volume keys to the TV (#171). Started by MediaControlsPlugin while the app sees media; keeps
 * polling after the app closes, and stops itself per CardState's rules.
 */
public class MediaControlsService extends Service {

    static final String ACTION_SYNC = "ca.matthieugagne.tvhub.media.SYNC";
    static final String ACTION_SESSION = "ca.matthieugagne.tvhub.media.SESSION";
    static final String ACTION_KEY = "ca.matthieugagne.tvhub.media.KEY";
    static final String ACTION_DISMISS = "ca.matthieugagne.tvhub.media.DISMISS";
    static final String EXTRA_IP = "ip";
    static final String EXTRA_KEY = "key";

    private static final String CHANNEL_ID = "tv_playback";
    private static final int NOTIFICATION_ID = 171;
    private static final long POLL_MS = 2000;
    private static final long AFTER_KEY_MS = 300;
    private static final String CUSTOM_REPLAY = "replay";
    private static final String CUSTOM_FWD = "fwd";

    /** True from onCreate to onDestroy; read by MediaControlsPlugin to pick startService vs startForegroundService. */
    static volatile boolean running = false;
    /** Set when the user dismisses the card; cleared by MediaControlsPlugin. */
    static volatile boolean dismissed = false;
    /** The last open session the app sent; kept while the app is closed. */
    static volatile CardState.Session session = null;

    private final Handler main = new Handler(Looper.getMainLooper());
    private ScheduledExecutorService worker;
    private MediaSessionCompat mediaSession;
    private volatile EcpClient ecp;
    private volatile Bitmap art;
    private CardState state;        // worker thread only
    private String artKey;          // worker thread only
    private CardState.Card shown;   // main thread only
    private Bitmap shownArt;        // main thread only
    private boolean foreground = false;
    private boolean destroyed = false;

    @Override public IBinder onBind(Intent intent) {
        return null;
    }

    @Override public void onCreate() {
        super.onCreate();
        running = true;
        worker = Executors.newSingleThreadScheduledExecutor();
        getSystemService(NotificationManager.class).createNotificationChannel(
            new NotificationChannel(CHANNEL_ID, "Playing on the TV", NotificationManager.IMPORTANCE_LOW));
        mediaSession = new MediaSessionCompat(this, "tvhub-tv");
        mediaSession.setPlaybackToRemote(new VolumeProviderCompat(VolumeProviderCompat.VOLUME_CONTROL_RELATIVE, 100, 50) {
            @Override public void onAdjustVolume(int direction) {
                if (direction > 0) press("VolumeUp");
                else if (direction < 0) press("VolumeDown");
            }
        });
        mediaSession.setCallback(new MediaSessionCompat.Callback() {
            @Override public void onPlay() { press("Play"); }

            @Override public void onPause() { press("Play"); }

            @Override public void onCustomAction(String action, Bundle extras) {
                if (CUSTOM_REPLAY.equals(action)) press("InstantReplay");
                else if (CUSTOM_FWD.equals(action)) press("Fwd");
            }
        });
        mediaSession.setSessionActivity(openAppIntent());
        mediaSession.setActive(true);
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? null : intent.getAction();
        if (ACTION_SYNC.equals(action)) {
            if (!foreground) {
                // Must run within 5 s of startForegroundService.
                ServiceCompat.startForeground(this, NOTIFICATION_ID, notification(null),
                    Build.VERSION.SDK_INT >= 29 ? ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK : 0);
                foreground = true;
            }
            String ip = intent.getStringExtra(EXTRA_IP);
            EcpClient current = ecp;
            if (ip != null && (current == null || !ip.equals(current.ip))) ecp = new EcpClient(ip, new EcpClient.UrlHttp());
            if (state == null) {
                state = new CardState(System.currentTimeMillis());
                worker.scheduleWithFixedDelay(this::poll, 0, POLL_MS, TimeUnit.MILLISECONDS);
            }
        } else if (ACTION_SESSION.equals(action)) {
            worker.execute(this::poll);
        } else if (ACTION_KEY.equals(action)) {
            press(intent.getStringExtra(EXTRA_KEY));
        } else if (ACTION_DISMISS.equals(action)) {
            dismissed = true;
            stopSelf();
        }
        if (!foreground) stopSelf(); // a stale PendingIntent started a fresh instance: nothing to show
        return START_NOT_STICKY;
    }

    @Override public void onDestroy() {
        destroyed = true;
        running = false;
        worker.shutdownNow();
        mediaSession.setActive(false);
        mediaSession.release();
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    /** Worker thread. */
    private void poll() {
        EcpClient client = ecp;
        if (client == null || state == null) return;
        CardState.Decision d = state.next(client.poll(), session, System.currentTimeMillis());
        if (d.kind == CardState.Decision.Kind.SHOW) loadArtwork(client, d.card);
        main.post(() -> apply(d));
    }

    /** Worker thread: one download per backdrop/poster URL or app icon; a failure waits for the next change. */
    private void loadArtwork(EcpClient client, CardState.Card card) {
        String key = card.artworkUrl != null ? card.artworkUrl : card.iconAppId != null ? "icon:" + card.iconAppId : null;
        if (key == null || key.equals(artKey)) return;
        artKey = key;
        byte[] bytes = card.artworkUrl != null ? client.fetch(card.artworkUrl) : client.icon(card.iconAppId);
        art = bytes == null ? null : BitmapFactory.decodeByteArray(bytes, 0, bytes.length);
    }

    /** Main thread. */
    private void apply(CardState.Decision d) {
        if (destroyed) return;
        if (d.kind == CardState.Decision.Kind.STOP) {
            stopSelf();
            return;
        }
        if (d.kind == CardState.Decision.Kind.KEEP) return;
        Bitmap bitmap = art;
        if (d.card.equals(shown) && bitmap == shownArt) return;
        shown = d.card;
        shownArt = bitmap;
        mediaSession.setMetadata(metadata(d.card, bitmap));
        mediaSession.setPlaybackState(playbackState(d.card));
        getSystemService(NotificationManager.class).notify(NOTIFICATION_ID, notification(d.card));
    }

    private void press(String key) {
        EcpClient client = ecp;
        if (client == null || key == null || destroyed) return;
        worker.execute(() -> {
            client.keypress(key);
            try {
                Thread.sleep(AFTER_KEY_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                return;
            }
            poll();
        });
    }

    private static MediaMetadataCompat metadata(CardState.Card c, Bitmap bitmap) {
        MediaMetadataCompat.Builder b = new MediaMetadataCompat.Builder()
            .putString(MediaMetadataCompat.METADATA_KEY_TITLE, c.title)
            .putString(MediaMetadataCompat.METADATA_KEY_ARTIST, c.subtitle)
            .putString(MediaMetadataCompat.METADATA_KEY_DISPLAY_TITLE, c.title)
            .putString(MediaMetadataCompat.METADATA_KEY_DISPLAY_SUBTITLE, c.subtitle);
        if (c.durationS != null) b.putLong(MediaMetadataCompat.METADATA_KEY_DURATION, c.durationS * 1000);
        if (bitmap != null) b.putBitmap(MediaMetadataCompat.METADATA_KEY_ART, bitmap);
        return b.build();
    }

    /** No ACTION_SEEK_TO: ECP can't jump to a time, so the bar is display-only. */
    private static PlaybackStateCompat playbackState(CardState.Card c) {
        int st = c.play == CardState.Play.PLAYING ? PlaybackStateCompat.STATE_PLAYING
            : c.play == CardState.Play.PAUSED ? PlaybackStateCompat.STATE_PAUSED
            : PlaybackStateCompat.STATE_BUFFERING;
        long position = c.positionS == null ? PlaybackStateCompat.PLAYBACK_POSITION_UNKNOWN : c.positionS * 1000;
        return new PlaybackStateCompat.Builder()
            .setActions(PlaybackStateCompat.ACTION_PLAY | PlaybackStateCompat.ACTION_PAUSE | PlaybackStateCompat.ACTION_PLAY_PAUSE)
            .addCustomAction(CUSTOM_REPLAY, "Back", android.R.drawable.ic_media_rew)
            .addCustomAction(CUSTOM_FWD, "Forward", android.R.drawable.ic_media_ff)
            .setState(st, position, c.play == CardState.Play.PLAYING ? 1f : 0f)
            .build();
    }

    private Notification notification(CardState.Card c) {
        boolean playing = c != null && c.play == CardState.Play.PLAYING;
        return new NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(c == null ? "On the TV" : c.title)
            .setContentText(c == null ? null : c.subtitle)
            .setLargeIcon(c == null ? null : shownArt)
            .setContentIntent(openAppIntent())
            .setDeleteIntent(serviceIntent(ACTION_DISMISS, null, 1))
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setOngoing(playing)
            .addAction(android.R.drawable.ic_media_rew, "Back", serviceIntent(ACTION_KEY, "InstantReplay", 2))
            .addAction(playing ? android.R.drawable.ic_media_pause : android.R.drawable.ic_media_play,
                playing ? "Pause" : "Play", serviceIntent(ACTION_KEY, "Play", 3))
            .addAction(android.R.drawable.ic_media_ff, "Forward", serviceIntent(ACTION_KEY, "Fwd", 4))
            .setStyle(new androidx.media.app.NotificationCompat.MediaStyle()
                .setMediaSession(mediaSession.getSessionToken())
                .setShowActionsInCompactView(0, 1, 2))
            .build();
    }

    private PendingIntent openAppIntent() {
        Intent i = new Intent(this, MainActivity.class)
            .putExtra(MediaControlsPlugin.EXTRA_OPEN_NOW_PLAYING, true)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        return PendingIntent.getActivity(this, 0, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    private PendingIntent serviceIntent(String action, String key, int requestCode) {
        Intent i = new Intent(this, MediaControlsService.class).setAction(action);
        if (key != null) i.putExtra(EXTRA_KEY, key);
        return PendingIntent.getService(this, requestCode, i, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }
}
```

- [ ] **Step 4: `MediaControlsPlugin.java`**

```java
package ca.matthieugagne.tvhub;

import android.content.Intent;
import androidx.core.content.ContextCompat;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Bridge for the phone media card (#171): src/lib/mediaControls.ts. */
@CapacitorPlugin(name = "MediaControls")
public class MediaControlsPlugin extends Plugin {

    static final String EXTRA_OPEN_NOW_PLAYING = "ca.matthieugagne.tvhub.OPEN_NOW_PLAYING";

    @Override public void load() {
        openFrom(getActivity().getIntent());
    }

    @Override protected void handleOnNewIntent(Intent intent) {
        super.handleOnNewIntent(intent);
        openFrom(intent);
    }

    /** Opening tvhub again brings back a dismissed card on the next poll. */
    @Override protected void handleOnResume() {
        super.handleOnResume();
        MediaControlsService.dismissed = false;
    }

    /** Retained until the app listens, so a cold start from the card still reaches Now Playing. */
    private void openFrom(Intent intent) {
        if (intent == null || !intent.getBooleanExtra(EXTRA_OPEN_NOW_PLAYING, false)) return;
        intent.removeExtra(EXTRA_OPEN_NOW_PLAYING);
        notifyListeners("openNowPlaying", new JSObject(), true);
    }

    @PluginMethod
    public void sync(PluginCall call) {
        String ip = call.getString("ip");
        boolean media = Boolean.TRUE.equals(call.getBoolean("media", false));
        if (!media) {
            MediaControlsService.dismissed = false; // the TV left the media state
            call.resolve();
            return;
        }
        if (ip == null || ip.isEmpty() || MediaControlsService.dismissed) {
            call.resolve();
            return;
        }
        Intent i = new Intent(getContext(), MediaControlsService.class)
            .setAction(MediaControlsService.ACTION_SYNC)
            .putExtra(MediaControlsService.EXTRA_IP, ip);
        try {
            if (MediaControlsService.running) getContext().startService(i);
            else ContextCompat.startForegroundService(getContext(), i);
            call.resolve();
        } catch (RuntimeException e) {
            call.reject("media card: " + e.getMessage());
        }
    }

    @PluginMethod
    public void update(PluginCall call) {
        JSObject s = call.getObject("session");
        MediaControlsService.session = s == null ? null : new CardState.Session(
            str(s, "title"), integer(s, "year"), str(s, "poster_url"), str(s, "backdrop_url"),
            str(s, "channel_id"), integer(s, "runtime"));
        if (MediaControlsService.running) {
            try {
                getContext().startService(new Intent(getContext(), MediaControlsService.class)
                    .setAction(MediaControlsService.ACTION_SESSION));
            } catch (RuntimeException ignored) {
                // the next poll reads the new session anyway
            }
        }
        call.resolve();
    }

    private static String str(JSObject o, String key) {
        return o.isNull(key) ? null : o.getString(key);
    }

    private static Integer integer(JSObject o, String key) {
        return o.isNull(key) ? null : o.getInteger(key);
    }
}
```

- [ ] **Step 5: Register the plugin**

In `MainActivity.onCreate`, after `registerPlugin(WakeOnLanPlugin.class);`:

```java
        registerPlugin(MediaControlsPlugin.class);
```

- [ ] **Step 6: Build**

```bash
cd frontend && npm run build && npx cap sync android && cd android
pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest assembleDebug"
```

Expected: BUILD SUCCESSFUL, and `app/build/outputs/apk/debug/app-debug.apk` exists. Fix any compile errors in the code you just wrote. If `androidx.media` 1.7.0 fails to resolve, use the newest 1.7.x from Google Maven and note it.

- [ ] **Step 7: Commit**

```bash
git add frontend/android
git commit -m "feat(android): media card service and plugin for what's playing on the TV (#171)"
```

---

### Task 6: Device verification (main session only, it uses the app token)

**Files:** none. This is runtime evidence. Store screenshots under `$TEMP`, not in the repo.

- [ ] **Step 1: Install the debug build with the backend URL, token and TV IP injected**

```bash
pwsh frontend/scripts/emulator.ps1 -Apk frontend/android/app/build/outputs/apk/debug/app-debug.apk
```

Expected: the script reports both connections OK. Set `TV=$(grep -oP 'tv_ip\s*=\s*"\K[^"]+' config.toml)` for the ECP commands below, and set `ADB="adb -s emulator-5554"` (use the serial printed by `adb devices`).

- [ ] **Step 2: Run the spec's 8 checks.** Capture evidence for each with `$ADB exec-out screencap -p > "$TEMP/mc-N.png"` and `$ADB shell dumpsys media_session | grep -A12 tvhub-tv`.

1. **Card with artwork:**
   - Play a film from tvhub (Lookup → Play), then lock the screen: `$ADB shell input keyevent 223`. Wake it with `$ADB shell input keyevent 224`.
   - Open the shade: `$ADB shell cmd statusbar expand-settings`.
   - The card shows the title, the backdrop (or the poster if TMDB has none) and progress.
   - `dumpsys` shows `state=PlaybackState {state=PLAYING(3)` and a `description=<title>`.
2. **Buttons:** tap Play/Pause, Back and Forward on the card. The TV reacts, and `curl -s http://$TV:8060/query/media-player` shows the state change.
3. **Volume:** `$ADB shell input keyevent 24` (and 25) with the screen locked. The TV's volume changes. `dumpsys` shows `volumeType=2` (remote).
4. **App swiped away:** run `$ADB shell am kill ca.matthieugagne.tvhub`, then swipe the app from Recents (`$ADB shell input keyevent KEYCODE_APP_SWITCH`, then a swipe). The card stays and its position keeps advancing over two screenshots taken 4 s apart.
5. **Standby:** `curl -s -X POST http://$TV:8060/keypress/PowerOff`. The card is gone within about 2 s. Afterwards, `curl -s -X POST http://$TV:8060/keypress/PowerOn`.
6. **Home screen:** start media again with the app open, then `curl -s -X POST http://$TV:8060/keypress/Home`. The card is still there at 1:50 and gone by 2:10.
7. **Dismiss, then reopen:**
   - Pause, open the shade and dismiss the card (swipe or long-press → Hide). It stays gone through several 2 s polls while the app stays in the background.
   - Open tvhub: the card returns within about 2 s.
   - If the dismissal doesn't remove it, record what Android did. This is the spec's known risk; report it and don't paper over it.
8. **Unmatched app:** start Netflix or YouTube on the TV with the Roku remote (`curl -X POST http://$TV:8060/launch/837`) and play something. The card shows the app name, "On the TV" and the app icon.

Also check a tap on the card: it opens tvhub on Now Playing, including from a cold start (`am kill` first).

- [ ] **Step 3: Record the result**

Write down each check's pass/fail with its screenshot path for the PR body. Any failure loops back to the task that owns it. Fix one variable at a time.

---

### Task 7: Finish

- [ ] **Step 1: Full checks once**

```bash
uv run pytest -q
cd frontend && npm run check && npm test && cd android && pwsh -NoProfile -Command "./gradlew.bat testDebugUnitTest" && cd ../..
```

Expected: all green.

- [ ] **Step 2: Open the PR**

Write the PR body to a temp file:

- Summary
- The Task 6 evidence table
- The known limits: display-only progress bar, the card starts only after opening tvhub, artwork order
- `Closes #171`

Then:

```bash
gh pr create --title "Phone media controls for what's playing on the TV (#171)" --body-file "$TEMP/pr-171.md"
```

- [ ] **Step 3: After the merge** (the `land` skill): remove the #171 row from `docs/backlog.md`. After the next `android-v*` release, repeat checks 1, 3 and 7 on the physical Pixel. Lock-screen volume routing can differ from the emulator.
