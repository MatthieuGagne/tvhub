# Now Playing Section Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the Now Playing card into its own tab (plus a mini strip on other views) that matches or attaches the film on the TV, controls playback, shows remaining time, closes sessions to the diary, and resumes the last unfinished film; the Android app's volume buttons drive the TV; YouTube becomes a service.

**Architecture:** Backend first, additive: session rows gain `year`/`channel_id`, `GET /api/sessions/current`, `POST /api/sessions/attach`, `POST /api/sessions/{id}/progress`, and a YouTube rule. Frontend then gets pure derivation (`nowPlaying.ts`, vitest), one shared runes store (`nowPlayingStore.svelte.ts`) with a single poll loop, two components (`NowPlayingMini`, `NowPlayingTab`), and the App wiring that retires the old card and global prompt. Legacy backend surface (`/api/prompt`, `film` in now-playing, `open_session`) is removed only after the frontend stops using it, so every commit runs. The Android volume-button plugin comes last.

**Tech Stack:** Python 3.13, FastAPI, sqlite/libsql, pytest, uv; Svelte 5 (runes), TypeScript, Vite 8, vitest + happy-dom; Capacitor 9 (Android, Java).

**Spec:** `docs/superpowers/specs/2026-12-19-now-playing-design.md` — read it alongside this plan.

## Global Constraints

- Backend tests: `uv run pytest` from the repo root. Frontend: `npm run check` and `npm test` in `frontend/`.
- Use `pwsh`, never `powershell`. Paths with forward slashes.
- No schema change: attached sessions use `plan='open'`, `launch_check='ok'`.
- Attach works only for a channel belonging to a **subscribed** service.
- Polling: TV state every 2 s, session state every 10 s, only while the document is visible; progress write-back at most every 30 s plus once per state change.
- "Ends at" shows only while the state is `play`.
- Transport keys: `InstantReplay`, `Rev`, `Play`, `Fwd`. Mini strip: `Play` only.
- Volume buttons: Android app only; captured only while the TV status is `connected`.
- Metadata separator is ` · `; year renders as `(year)` in muted text after the title.
- Time-valued test assertions use tolerances, never strict equality on clock-derived values.
- Work happens in a worktree at `.worktrees/feat/now-playing` (branch `feat/now-playing`), created with `git worktree add`.

## File map

| File | Change |
|---|---|
| `src/tvhub/library.py` | `_SESSION_SELECT` adds `year`, `channel_id`; new `resumable_session`, `close_open_sessions` |
| `src/tvhub/core.py` | new `Hub.current_sessions`, `Hub.attach`, `Hub.record_progress`; later remove `Hub.prompt`, `film` from `now_playing`, `open_session` from `remote_context` |
| `src/tvhub/api.py` | new routes `GET /api/sessions/current`, `POST /api/sessions/attach`, `POST /api/sessions/{id}/progress`; later remove `GET /api/prompt` |
| `src/tvhub/cli/play.py` | `tvhub prompt` reads `current_sessions()["open"]` |
| `src/tvhub/resolver.py` | YouTube `ServiceRule` |
| `config.toml` (local, git-ignored) | add `"youtube"` to `services` |
| `frontend/src/lib/api.ts` | `Session.year/channel_id`, `CurrentSessions`, `currentSessions/attach/progress`; later drop `NowPlaying.film`, `RemoteContext.open_session`, `prompt` |
| `frontend/src/lib/nowPlaying.ts` (new) | pure: `deriveNow`, `progressDue`, `clock`, `clockTime`, `STATE_LABEL` |
| `frontend/src/lib/nowPlaying.test.ts` (new) | vitest for the above |
| `frontend/src/lib/nowPlayingStore.svelte.ts` (new) | shared store, poll loop, progress write-back |
| `frontend/src/lib/NowPlayingMini.svelte` (new) | mini strip |
| `frontend/src/lib/NowPlayingTab.svelte` (new) | the tab |
| `frontend/src/lib/NowPlaying.svelte` | deleted |
| `frontend/src/lib/Remote.svelte` | drop the embedded card |
| `frontend/src/App.svelte` | nav tab, mini strip, remove global prompt, volume keys |
| `frontend/src/lib/tv.ts` | native `nowPlaying` stops reading sessions |
| `frontend/src/lib/volumeKeys.ts` (new) | Capacitor plugin binding |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/VolumeKeysPlugin.java` (new) | captures volume keys |
| `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MainActivity.java` | registers plugin, `dispatchKeyEvent` |

---

### Task 1: Session rows carry year and channel; current sessions endpoint

**Files:**
- Modify: `src/tvhub/library.py:17-19` (`_SESSION_SELECT`), after `latest_open_session` (~line 350)
- Modify: `src/tvhub/core.py` (`# --- sessions` section, after `prompt`)
- Modify: `src/tvhub/api.py` (before `@app.get("/api/sessions/{session_id}")`)
- Test: `tests/test_library.py`, `tests/test_core.py`, `tests/test_api.py`

**Interfaces:**
- Produces: every session row/dict has `year: int | None` and `channel_id: str | None`. `library.resumable_session(conn) -> sqlite3.Row | None`. `Hub.current_sessions() -> {"open": dict | None, "resume": dict | None}`. `GET /api/sessions/current` returns that dict.

- [ ] **Step 1: Write the failing tests**

`tests/test_library.py`, after `test_session_lifecycle`:

```python
def test_session_rows_carry_year_and_channel(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        sid = library.create_session(conn, fid, "tubi", "open", NOW)
    row = library.get_session(conn, sid)
    assert (row["year"], row["channel_id"]) == (1982, "41468")


def test_resumable_session_is_latest_closed_when_unfinished(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        s1 = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, s1, "unfinished", NOW)
    assert library.resumable_session(conn)["id"] == s1
    with conn:
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
    assert library.resumable_session(conn)["id"] == s1  # an open session is not resumable
    with conn:
        library.close_session(conn, s2, "finished", LATER)
    assert library.resumable_session(conn) is None  # the latest closed one was finished
```

`tests/test_core.py`, after `test_prompt_and_close`:

```python
def test_current_sessions_open_and_resume(env) -> None:
    hub, *_ = env
    assert hub.current_sessions() == {"open": None, "resume": None}
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    current = hub.current_sessions()
    assert current["resume"] is None
    assert (current["open"]["id"], current["open"]["year"], current["open"]["channel_id"]) == (session_id, 1968, "41468")
    hub.close(session_id, "unfinished")
    assert hub.current_sessions() == {"open": None, "resume": hub.session(session_id)}
```

`tests/test_api.py`, after `test_close`:

```python
def test_current_sessions_endpoint(setup) -> None:
    client, _ = setup
    assert client.get("/api/sessions/current").json() == {"open": None, "resume": None}
    session_id = client.post(
        f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}
    ).json()["session_id"]
    body = client.get("/api/sessions/current").json()
    assert (body["open"]["id"], body["open"]["channel_id"]) == (session_id, "41468")
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_library.py tests/test_core.py tests/test_api.py -k "year_and_channel or resumable or current_sessions" -v`
Expected: FAIL (`KeyError: 'year'`/`'channel_id'`, `AttributeError: resumable_session`/`current_sessions`, 422 on `/api/sessions/current`).

- [ ] **Step 3: Implement**

`src/tvhub/library.py`, replace `_SESSION_SELECT`:

```python
_SESSION_SELECT = (
    "SELECT s.*, f.title, f.year, f.poster_url, f.letterboxd_slug, sv.roku_channel_id AS channel_id"
    " FROM play_session s JOIN film f ON f.id = s.film_id LEFT JOIN service sv ON sv.id = s.service_id"
)
```

After `latest_open_session`:

```python
def resumable_session(conn: sqlite3.Connection) -> sqlite3.Row | None:
    """The most recently started closed session, when it was left unfinished."""
    row = conn.execute(
        f"{_SESSION_SELECT} WHERE s.status != 'playing' ORDER BY s.started_at DESC, s.id DESC LIMIT 1"
    ).fetchone()
    return row if row is not None and row["status"] == "unfinished" else None
```

`src/tvhub/core.py`, after `prompt`:

```python
    def current_sessions(self) -> dict:
        """The open session to match or close out, and the unfinished one to resume."""
        with self._db() as conn:
            open_row = library.latest_open_session(conn)
            resume = library.resumable_session(conn)
        return {"open": dict(open_row) if open_row else None, "resume": dict(resume) if resume else None}
```

`src/tvhub/api.py`, insert **before** `@app.get("/api/sessions/{session_id}")` (FastAPI matches in order; `{session_id}` would otherwise swallow `current` and return 422):

```python
    @app.get("/api/sessions/current")
    def current_sessions() -> dict:
        return hub.current_sessions()
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_library.py tests/test_core.py tests/test_api.py tests/test_remote_mode.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/library.py src/tvhub/core.py src/tvhub/api.py tests/test_library.py tests/test_core.py tests/test_api.py
git commit -m "feat(api): current sessions with year, channel and resumable session"
```

---

### Task 2: Attach a film and record progress

**Files:**
- Modify: `src/tvhub/library.py` (after `close_session`)
- Modify: `src/tvhub/core.py` (sessions section, after `current_sessions`)
- Modify: `src/tvhub/api.py` (body models; routes after `close`)
- Test: `tests/test_core.py`, `tests/test_api.py`, `tests/test_remote_mode.py`

**Interfaces:**
- Consumes: `Hub.current_sessions` (Task 1).
- Produces: `library.close_open_sessions(conn, status: str, now: str) -> None`. `Hub.attach(film_id: int, channel_id: str) -> dict` (session dict). `Hub.record_progress(session_id: int, position_s: int | None, duration_s: int | None) -> dict`. `POST /api/sessions/attach {film_id, channel_id}` → session; `POST /api/sessions/{id}/progress {position_s, duration_s}` → session.

- [ ] **Step 1: Write the failing tests**

`tests/test_core.py`, after `test_current_sessions_open_and_resume`:

```python
def test_attach_creates_open_session_and_closes_previous(env) -> None:
    hub, fake, *_ = env
    fid = film_id(hub)
    earlier, _ = hub.play(fid, "tubi", "open")
    fake.calls.clear()
    session = hub.attach(fid, "13")  # Prime Video's channel
    assert (session["service_id"], session["plan"], session["launch_check"], session["status"]) == (
        "prime", "open", "ok", "playing",
    )
    assert hub.session(earlier)["status"] == "unfinished"
    assert hub.current_sessions()["open"]["id"] == session["id"]
    assert fake.calls == []  # attaching never talks to the TV


def test_attach_rejects_unknown_film_and_unsubscribed_channel(env) -> None:
    hub, *_ = env
    with pytest.raises(NotFound):
        hub.attach(999, "13")
    with pytest.raises(Conflict):
        hub.attach(film_id(hub), "291097")  # Disney+ is known but not subscribed here


def test_record_progress(env) -> None:
    hub, *_ = env
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    s = hub.record_progress(session_id, 600, 5400)
    assert (s["last_position_s"], s["duration_s"]) == (600, 5400)
    with pytest.raises(NotFound):
        hub.record_progress(999, 1, 2)
    hub.close(session_id, "unfinished")
    with pytest.raises(Conflict):
        hub.record_progress(session_id, 1, 2)
```

`tests/test_api.py`, after `test_current_sessions_endpoint`:

```python
def test_attach_and_progress_endpoints(setup) -> None:
    client, _ = setup
    fid = film_id(client)
    r = client.post("/api/sessions/attach", json={"film_id": fid, "channel_id": "41468"})
    assert (r.status_code, r.json()["service_id"]) == (200, "tubi")
    session_id = r.json()["id"]
    r = client.post(f"/api/sessions/{session_id}/progress", json={"position_s": 61, "duration_s": 6799})
    assert (r.json()["last_position_s"], r.json()["duration_s"]) == (61, 6799)
    r = client.post("/api/sessions/attach", json={"film_id": fid, "channel_id": "13"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")
    r = client.post("/api/sessions/attach", json={"film_id": 999, "channel_id": "41468"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
```

`tests/test_remote_mode.py`, after `test_record_launch_check`:

```python
def test_attach_and_progress_work_in_remote_mode(remote) -> None:
    hub, fake = remote
    session = hub.attach(film_id(hub), "41468")
    assert hub.record_progress(session["id"], 30, 5400)["last_position_s"] == 30
    assert fake.calls == []
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run pytest tests/test_core.py tests/test_api.py tests/test_remote_mode.py -k "attach or progress" -v`
Expected: FAIL (`AttributeError: 'Hub' object has no attribute 'attach'`; 404/405 on the routes).

- [ ] **Step 3: Implement**

`src/tvhub/library.py`, after `close_session`:

```python
def close_open_sessions(conn: sqlite3.Connection, status: str, now: str) -> None:
    conn.execute("UPDATE play_session SET status = ?, ended_at = ? WHERE status = 'playing'", (status, now))
```

`src/tvhub/core.py`, after `current_sessions`:

```python
    def attach(self, film_id: int, channel_id: str) -> dict:
        """Record that `film_id` is what the TV shows on `channel_id`, which tvhub did not launch."""
        with self._db() as conn:
            if library.get_film(conn, film_id) is None:
                raise NotFound(f"film {film_id}")
            service = next(
                (s for s in library.list_services(conn, subscribed_only=True) if s.channel_id == channel_id), None
            )
            if service is None:
                raise Conflict(f"no subscribed service plays on channel {channel_id}")
            now = self.now()
            library.close_open_sessions(conn, "unfinished", now)
            session_id = library.create_session(conn, film_id, service.id, "open", now)
            library.set_launch_check(conn, session_id, "ok")  # nothing was launched, so nothing to verify
        return self.session(session_id)

    def record_progress(self, session_id: int, position_s: int | None, duration_s: int | None) -> dict:
        with self._db() as conn:
            self._open_session(conn, session_id)
            library.update_session_progress(conn, session_id, position_s, duration_s)
        return self.session(session_id)
```

`src/tvhub/api.py`, body models after `CloseBody`:

```python
class AttachBody(BaseModel):
    film_id: int
    channel_id: str


class ProgressBody(BaseModel):
    position_s: int | None = None
    duration_s: int | None = None
```

Routes, after the `close` route:

```python
    @app.post("/api/sessions/attach")
    def attach(body: AttachBody) -> dict:
        return hub.attach(body.film_id, body.channel_id)

    @app.post("/api/sessions/{session_id}/progress")
    def progress(session_id: int, body: ProgressBody) -> dict:
        return hub.record_progress(session_id, body.position_s, body.duration_s)
```

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run pytest tests/test_library.py tests/test_core.py tests/test_api.py tests/test_remote_mode.py -v`
Expected: all PASS.

- [ ] **Step 5: Commit**

```bash
git add src/tvhub/library.py src/tvhub/core.py src/tvhub/api.py tests/test_core.py tests/test_api.py tests/test_remote_mode.py
git commit -m "feat(api): attach a film to what the TV plays, and record progress"
```

---

### Task 3: YouTube service

Needs the real TV and network. The rule's values come from three checkpoints; record each result in the rule's comments with today's date, as the other rules do.

**Files:**
- Modify: `src/tvhub/resolver.py` (append to `RULES`, after `fawesome`)
- Modify: `config.toml` (local, git-ignored: append `"youtube"` to `services`)
- Test: `tests/test_resolver.py`

**Interfaces:**
- Produces: `rule_for("youtube")` with `channel_id="837"` (or the confirmed id).

- [ ] **Step 1: Checkpoint A — channel id and app name.** Run `uv run tvhub probe info`. Find the YouTube line. Expected: id `837`, name `YouTube`. Use the printed id and exact name in Step 4.
- [ ] **Step 2: Checkpoint B — JustWatch package name.** Run `uv run tvhub jw offers tmdb:10331` (Night of the Living Dead, public domain and usually free on YouTube). Expected: a line whose first column is the YouTube free package's technical name (likely `youtubefree`). If that film has none, try `uv run tvhub jw offers "Nosferatu 1922"`. Record the technical name and one full `target_url`.
- [ ] **Step 3: Checkpoint C — deep link.** Take the 11-character video id from the `target_url` (`watch?v=<id>`). Run `uv run tvhub probe launch 837 --content-id <id> --media-type movie --seconds 20`. Pass = the watch output reaches `state=play` on the video. If not, retry once with `--media-type live`. Record which media type played, or that neither did.
- [ ] **Step 4: Write the failing test**

`tests/test_resolver.py`, at the end (use the technical name from Checkpoint B; the URL is the shape JustWatch returns):

```python
YOUTUBE = StreamOffer("youtubefree", "YouTube Free", "https://www.youtube.com/watch?v=abcdefghijk")


def test_youtube_rule_matches_only_the_free_offer() -> None:
    assert rule_for("youtube").channel_id == "837"
    assert offered_services([YOUTUBE]) == {"youtube"}
    assert offered_services([StreamOffer("youtubepremium", "YouTube Premium", "https://www.youtube.com/")]) == set()
```

Plus, by Checkpoint C's result, exactly one of:

```python
def test_youtube_deep_links_video_id() -> None:  # Checkpoint C played the video
    assert links_from_offers([YOUTUBE]) == {"youtube": ("abcdefghijk", "movie")}  # "live" if that media type played
```

```python
def test_youtube_is_open_only() -> None:  # Checkpoint C did not play the video
    assert links_from_offers([YOUTUBE]) == {}
```

- [ ] **Step 5: Run the test to verify it fails**

Run: `uv run pytest tests/test_resolver.py -k youtube -v`
Expected: FAIL with `KeyError: 'youtube'`.

- [ ] **Step 6: Implement** — append to `RULES` in `src/tvhub/resolver.py` after the `fawesome` rule. Deep-link variant (Checkpoint C passed):

```python
    ServiceRule(
        id="youtube",
        name="YouTube",
        channel_id="837",
        app_name_re=r"^YouTube$",
        offer_service_re=r"^youtubefree$",  # <date>: free-with-ads films only; Premium and rentals are not offered
        url_re=r"youtube\.com/watch\?v=([\w-]{11})",
        media_type="movie",  # <date>: contentId=<video id> with this media type played the film (Checkpoint C)
        post_launch_key=None,
    ),
```

Open-only variant (Checkpoint C failed): same, but `url_re=r"(?!)",  # <date>: the Roku YouTube app ignored contentId; open-channel only` and no `media_type` line. Replace `<date>` with the day you ran the checkpoints, and `837`/`^YouTube$`/`^youtubefree$` with any different value the checkpoints showed.

Then add `"youtube"` as the last entry of `services` in the local `config.toml` (not committed).

- [ ] **Step 7: Run the tests to verify they pass**

Run: `uv run pytest tests/test_resolver.py tests/test_core.py tests/test_library.py -v`
Expected: all PASS.

- [ ] **Step 8: Commit**

```bash
git add src/tvhub/resolver.py tests/test_resolver.py
git commit -m "feat: YouTube service rule"
```

---

### Task 4: Frontend API client and pure Now Playing derivation

**Files:**
- Modify: `frontend/src/lib/api.ts` (`Session` type ~line 71; `api` object ~line 255)
- Modify: `frontend/src/lib/tv.test.ts` (the `Session` factory ~line 35)
- Create: `frontend/src/lib/nowPlaying.ts`
- Test: `frontend/src/lib/nowPlaying.test.ts`

**Interfaces:**
- Consumes: `GET /api/sessions/current`, `POST /api/sessions/attach`, `POST /api/sessions/{id}/progress` (Tasks 1–2).
- Produces (`api.ts`): `Session` gains `year: number | null; channel_id: string | null`. `type CurrentSessions = { open: Session | null; resume: Session | null }`. `api.currentSessions(): Promise<CurrentSessions>`, `api.attach(filmId: number, channelId: string): Promise<Session>`, `api.progress(id: number, body: { position_s: number | null; duration_s: number | null }): Promise<Session>`.
- Produces (`nowPlaying.ts`): `type TvNow`, `type NowView`, `STATE_LABEL`, `PROGRESS_EVERY_MS`, `type ProgressMark`, `deriveNow(tv, sessions, subscribed, nowMs): NowView`, `progressDue(last, sessionId, state, nowMs): boolean`, `clock(s: number): string`, `clockTime(d: Date): string`.

- [ ] **Step 1: Extend `api.ts`**

`Session` type gains two fields (after `poster_url`):

```ts
  year: number | null;
  channel_id: string | null;
```

After the `Session` type:

```ts
export type CurrentSessions = { open: Session | null; resume: Session | null };
```

In `api`, after `prompt`:

```ts
  currentSessions: () => call<CurrentSessions>('GET', '/api/sessions/current'),
  attach: (filmId: number, channelId: string) =>
    call<Session>('POST', '/api/sessions/attach', { film_id: filmId, channel_id: channelId }),
  progress: (id: number, body: { position_s: number | null; duration_s: number | null }) =>
    call<Session>('POST', `/api/sessions/${id}/progress`, body),
```

In `tv.test.ts`, the `Session` factory object gains `year: null, channel_id: null,` (after `poster_url: null,`).

- [ ] **Step 2: Write the failing tests** — `frontend/src/lib/nowPlaying.test.ts`:

```ts
import { describe, expect, it } from 'vitest';
import type { Session } from './api';
import { clock, deriveNow, PROGRESS_EVERY_MS, progressDue, type TvNow } from './nowPlaying';

const NOW = Date.UTC(2026, 11, 19, 20, 0, 0);

const session = (over: Partial<Session> = {}): Session => ({
  id: 1,
  film_id: 7,
  service_id: 'tubi',
  plan: 'open',
  status: 'playing',
  started_at: '2026-12-19T19:00:00+00:00',
  last_position_s: null,
  duration_s: null,
  launch_check: 'ok',
  title: 'Heat',
  poster_url: null,
  year: 1995,
  channel_id: '41468',
  ...over,
});

const tvNow = (over: Partial<TvNow> = {}): TvNow => ({
  app: { id: '41468', name: 'Tubi' },
  state: 'play',
  position_s: 600,
  duration_s: 6000,
  ...over,
});

const PRIME = { id: '13', name: 'Prime Video' };

describe('deriveNow', () => {
  it('matches the open session on the active channel', () => {
    const v = deriveNow(tvNow(), { open: session(), resume: null }, ['41468'], NOW);
    expect(v.matched).toBe(true);
    expect(v.can_attach).toBe(false);
  });

  it('does not match a session started on another app, and offers attach there', () => {
    const v = deriveNow(tvNow({ app: PRIME }), { open: session(), resume: null }, ['41468', '13'], NOW);
    expect(v.matched).toBe(false);
    expect(v.can_attach).toBe(true);
  });

  it('offers attach only on a subscribed app', () => {
    expect(deriveNow(tvNow({ app: PRIME }), null, ['41468'], NOW).can_attach).toBe(false);
    expect(deriveNow(tvNow({ app: null }), null, ['41468'], NOW).can_attach).toBe(false);
  });

  it('computes remaining time and the end clock while playing', () => {
    const v = deriveNow(tvNow(), null, [], NOW);
    expect(v.remaining_s).toBe(5400);
    expect(Math.abs((v.ends_at?.getTime() ?? 0) - (NOW + 5_400_000))).toBeLessThan(1000);
  });

  it('keeps remaining time but hides the end clock unless playing', () => {
    for (const state of ['pause', 'buffer']) {
      const v = deriveNow(tvNow({ state }), null, [], NOW);
      expect(v.remaining_s).toBe(5400);
      expect(v.ends_at).toBeNull();
    }
  });

  it('has no remaining time without a duration', () => {
    expect(deriveNow(tvNow({ duration_s: null }), null, [], NOW).remaining_s).toBeNull();
    expect(deriveNow(tvNow({ duration_s: 0 }), null, [], NOW).remaining_s).toBeNull();
  });

  it('flags media only for play, pause and buffer', () => {
    expect(deriveNow(tvNow({ state: 'buffer' }), null, [], NOW).media).toBe(true);
    expect(deriveNow(tvNow({ state: 'close' }), null, [], NOW).media).toBe(false);
    expect(deriveNow(null, null, [], NOW).media).toBe(false);
  });

  it('passes the resumable session through', () => {
    const resume = session({ id: 2, status: 'unfinished' });
    expect(deriveNow(null, { open: null, resume }, [], NOW).resume).toBe(resume);
  });
});

describe('progressDue', () => {
  const mark = { at: NOW, state: 'play', sessionId: 1 };

  it('sends the first report and none again within 30 s', () => {
    expect(progressDue(null, 1, 'play', NOW)).toBe(true);
    expect(progressDue(mark, 1, 'play', NOW + PROGRESS_EVERY_MS - 1)).toBe(false);
    expect(progressDue(mark, 1, 'play', NOW + PROGRESS_EVERY_MS)).toBe(true);
  });

  it('sends at once on a state change or another session', () => {
    expect(progressDue(mark, 1, 'pause', NOW + 1)).toBe(true);
    expect(progressDue(mark, 2, 'play', NOW + 1)).toBe(true);
  });

  it('never sends outside play and pause', () => {
    expect(progressDue(null, 1, 'buffer', NOW)).toBe(false);
    expect(progressDue(null, 1, 'close', NOW)).toBe(false);
  });
});

describe('clock', () => {
  it('formats minutes and hours', () => {
    expect(clock(65)).toBe('1:05');
    expect(clock(3725)).toBe('1:02:05');
  });
});
```

- [ ] **Step 3: Run the tests to verify they fail**

Run (in `frontend/`): `npx vitest run src/lib/nowPlaying.test.ts`
Expected: FAIL, cannot resolve `./nowPlaying`.

- [ ] **Step 4: Implement** — `frontend/src/lib/nowPlaying.ts`:

```ts
import type { CurrentSessions, NowPlaying, Session } from './api';

/** TV state only; the film comes from the session, never from the TV. */
export type TvNow = Pick<NowPlaying, 'app' | 'state' | 'position_s' | 'duration_s'>;

export type NowView = {
  tv: TvNow | null;
  open: Session | null;
  resume: Session | null;
  /** The open session is what the TV shows. */
  matched: boolean;
  /** The TV reports media: playing, paused or buffering. */
  media: boolean;
  remaining_s: number | null;
  /** Only while playing: paused or buffering, it keeps moving. */
  ends_at: Date | null;
  /** "What's this?" is available: nothing matched and the app is a subscribed service. */
  can_attach: boolean;
};

export const STATE_LABEL: Record<string, string> = { play: 'Playing', pause: 'Paused', buffer: 'Buffering' };
export const PROGRESS_EVERY_MS = 30_000;
export type ProgressMark = { at: number; state: string; sessionId: number };

export function deriveNow(
  tv: TvNow | null,
  sessions: CurrentSessions | null,
  subscribed: readonly string[],
  nowMs: number,
): NowView {
  const open = sessions?.open ?? null;
  const app = tv?.app ?? null;
  const matched = open !== null && app !== null && open.channel_id === app.id;
  const remaining_s =
    tv?.position_s != null && tv.duration_s ? Math.max(0, tv.duration_s - tv.position_s) : null;
  return {
    tv,
    open,
    resume: sessions?.resume ?? null,
    matched,
    media: tv !== null && Object.hasOwn(STATE_LABEL, tv.state),
    remaining_s,
    ends_at: remaining_s !== null && tv?.state === 'play' ? new Date(nowMs + remaining_s * 1000) : null,
    can_attach: !matched && app !== null && subscribed.includes(app.id),
  };
}

/** Whether a matched session's position should be written back now. */
export function progressDue(last: ProgressMark | null, sessionId: number, state: string, nowMs: number): boolean {
  if (state !== 'play' && state !== 'pause') return false;
  if (last === null || last.sessionId !== sessionId || last.state !== state) return true;
  return nowMs - last.at >= PROGRESS_EVERY_MS;
}

export function clock(s: number): string {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

export function clockTime(d: Date): string {
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
```

- [ ] **Step 5: Run the tests and the type check**

Run (in `frontend/`): `npx vitest run src/lib/nowPlaying.test.ts src/lib/tv.test.ts && npm run check`
Expected: PASS, 0 errors.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/api.ts frontend/src/lib/tv.test.ts frontend/src/lib/nowPlaying.ts frontend/src/lib/nowPlaying.test.ts
git commit -m "feat(ui): Now Playing derivation and session API client"
```

---

### Task 5: Shared Now Playing store

One poll loop feeds both the tab and the mini strip. It is wiring, so it has no unit test; the derivation it relies on is tested in Task 4, and Task 11 checks it at runtime.

**Files:**
- Create: `frontend/src/lib/nowPlayingStore.svelte.ts`

**Interfaces:**
- Consumes: `tv.nowPlaying()` (`tv.ts`), `api.currentSessions/progress/remoteContext`, `deriveNow`, `progressDue` (Task 4).
- Produces: `export const nowPlaying` with:
  - `view: NowView` (reactive, read-only)
  - `tvDown: boolean` (set by `App.svelte`)
  - `sessionsError: string | null`
  - `start(): () => void` (call from `onMount`; returns the cleanup)
  - `pollTv(): Promise<void>`, `refreshSessions(): Promise<void>`

- [ ] **Step 1: Implement** — `frontend/src/lib/nowPlayingStore.svelte.ts`:

```ts
import { api, describe, type CurrentSessions } from './api';
import { deriveNow, progressDue, type NowView, type ProgressMark, type TvNow } from './nowPlaying';
import { tv } from './tv';

const TV_POLL_MS = 2000;
const SESSIONS_POLL_MS = 10_000;

class NowPlayingStore {
  tvNow = $state<TvNow | null>(null);
  sessions = $state<CurrentSessions | null>(null);
  subscribed = $state<string[]>([]);
  tvDown = $state(false);
  sessionsError = $state<string | null>(null);
  now = $state(Date.now());
  view: NowView = $derived(deriveNow(this.tvNow, this.sessions, this.subscribed, this.now));

  #users = 0;
  #timers: ReturnType<typeof setInterval>[] = [];
  #mark: ProgressMark | null = null;

  /** Start polling while at least one component is mounted; returns the cleanup for `onMount`. */
  start(): () => void {
    if (this.#users++ === 0) {
      void this.#loadSubscribed();
      void this.pollTv();
      void this.refreshSessions();
      this.#timers = [
        setInterval(() => void this.pollTv(), TV_POLL_MS),
        setInterval(() => void this.refreshSessions(), SESSIONS_POLL_MS),
      ];
      document.addEventListener('visibilitychange', this.#onVisible);
    }
    return () => {
      if (--this.#users > 0) return;
      this.#timers.forEach(clearInterval);
      this.#timers = [];
      document.removeEventListener('visibilitychange', this.#onVisible);
    };
  }

  #onVisible = () => {
    if (document.hidden) return;
    void this.pollTv();
    void this.refreshSessions();
  };

  async #loadSubscribed() {
    try {
      this.subscribed = (await api.remoteContext()).subscribed_channels;
    } catch {
      // Without it "What's this?" stays hidden; the next start() retries.
    }
  }

  async pollTv() {
    if (this.tvDown) {
      this.tvNow = null;
      return;
    }
    if (document.hidden) return;
    try {
      const np = await tv.nowPlaying();
      this.tvNow = { app: np.app, state: np.state, position_s: np.position_s, duration_s: np.duration_s };
    } catch {
      this.tvNow = null; // the header's TV status indicator reports why
    }
    this.now = Date.now();
    this.#writeProgress();
  }

  async refreshSessions() {
    if (document.hidden) return;
    try {
      this.sessions = await api.currentSessions();
      this.sessionsError = null;
    } catch (e) {
      this.sessionsError = describe(e); // keep the last known sessions
    }
  }

  #writeProgress() {
    const { matched, open, tv: now } = this.view;
    if (!matched || open === null || now === null) return;
    if (!progressDue(this.#mark, open.id, now.state, this.now)) return;
    this.#mark = { at: this.now, state: now.state, sessionId: open.id };
    api.progress(open.id, { position_s: now.position_s, duration_s: now.duration_s }).catch(() => {
      this.#mark = null; // best effort: the next poll retries
    });
  }
}

export const nowPlaying = new NowPlayingStore();
```

- [ ] **Step 2: Type check**

Run (in `frontend/`): `npm run check`
Expected: 0 errors.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/lib/nowPlayingStore.svelte.ts
git commit -m "feat(ui): shared Now Playing store with progress write-back"
```

---

### Task 6: Mini strip component

**Files:**
- Create: `frontend/src/lib/NowPlayingMini.svelte`

**Interfaces:**
- Consumes: `nowPlaying` store (Task 5), `clock`, `STATE_LABEL` (Task 4), `tv.press`.
- Produces: `<NowPlayingMini onopen={() => void} />`. It renders nothing unless media is playing, paused or buffering, or a session is open.

- [ ] **Step 1: Implement** — `frontend/src/lib/NowPlayingMini.svelte`:

```svelte
<script lang="ts">
  import { onMount } from 'svelte';
  import { clock, STATE_LABEL } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';

  let { onopen }: { onopen: () => void } = $props();

  let failed = $state(false);
  const v = $derived(nowPlaying.view);
  const title = $derived(v.matched && v.open ? v.open.title : (v.tv?.app?.name ?? v.open?.title ?? ''));

  onMount(() => nowPlaying.start());

  async function toggle(event: MouseEvent) {
    event.stopPropagation(); // the strip itself opens the tab
    failed = false;
    try {
      await tv.press('Play');
      await nowPlaying.pollTv();
    } catch {
      failed = true;
    }
  }
</script>

{#if v.media || v.open}
  <div
    class="card mini"
    role="button"
    tabindex="0"
    onclick={onopen}
    onkeydown={(e) => e.key === 'Enter' && onopen()}
  >
    <div class="row">
      <div class="grow">
        <strong>{title}</strong>{#if v.open}<span class="badge" title="A session is open">●</span>{/if}
        <div class="muted">
          {#if v.media && v.tv}
            {STATE_LABEL[v.tv.state]}{#if v.remaining_s !== null}{` · ${clock(v.remaining_s)} left`}{/if}
          {:else}
            Not playing
          {/if}
        </div>
      </div>
      {#if v.media}
        <button type="button" title="Play / pause" class:error={failed} onclick={toggle}>⏯</button>
      {/if}
    </div>
  </div>
{/if}

<style>
  .mini { padding: 0.5rem 0.75rem; cursor: pointer; }
  .badge { color: var(--accent); margin-left: 0.4rem; font-size: 0.7rem; vertical-align: middle; }
</style>
```

- [ ] **Step 2: Type check**

Run (in `frontend/`): `npm run check`
Expected: 0 errors. Fix any a11y warning svelte-check reports on the strip before moving on.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/lib/NowPlayingMini.svelte
git commit -m "feat(ui): Now Playing mini strip"
```

---

### Task 7: Now Playing tab component

**Files:**
- Create: `frontend/src/lib/NowPlayingTab.svelte`

**Interfaces:**
- Consumes: `nowPlaying` store (Task 5); `clock`, `clockTime`, `STATE_LABEL` (Task 4); `api.search/film/filmById/attach/close/log`; `tv.press/play/iconUrl`; `FilmCard` (props `title, year, posterUrl, onclick, disabled`); `LogForm` (props `title, defaultDate, submit, ondone`).
- Produces: `<NowPlayingTab onopen={(filmId: number) => void} />`.

- [ ] **Step 1: Implement** — `frontend/src/lib/NowPlayingTab.svelte`:

```svelte
<script lang="ts">
  import { onMount } from 'svelte';
  import { api, describe, type SearchHit, type Session } from './api';
  import FilmCard from './FilmCard.svelte';
  import LogForm from './LogForm.svelte';
  import { clock, clockTime, STATE_LABEL } from './nowPlaying';
  import { nowPlaying } from './nowPlayingStore.svelte';
  import { tv } from './tv';

  let { onopen }: { onopen: (filmId: number) => void } = $props();

  const TRANSPORT = [
    { key: 'InstantReplay', label: '↺', title: 'Instant replay' },
    { key: 'Rev', label: '⏪', title: 'Rewind' },
    { key: 'Play', label: '⏯', title: 'Play / pause' },
    { key: 'Fwd', label: '⏩', title: 'Fast forward' },
  ];

  let error = $state<string | null>(null);
  let busy = $state(false);
  let logging = $state<Session | null>(null);
  let searching = $state(false);
  let query = $state('');
  let hits = $state<SearchHit[] | null>(null);

  const v = $derived(nowPlaying.view);
  const status = $derived(
    v.tv === null
      ? 'Unreachable'
      : v.tv.app === null
        ? 'Home'
        : (STATE_LABEL[v.tv.state] ?? 'Open'),
  );

  onMount(() => nowPlaying.start());

  async function press(key: string) {
    error = null;
    try {
      await tv.press(key);
      await nowPlaying.pollTv();
    } catch (e) {
      error = describe(e);
    }
  }

  async function close(session: Session, outcome: 'unfinished' | 'not_watched') {
    error = null;
    try {
      await api.close(session.id, outcome);
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    }
  }

  async function logged() {
    logging = null;
    await nowPlaying.refreshSessions();
  }

  async function search(event: SubmitEvent) {
    event.preventDefault();
    const q = query.trim();
    if (!q) return;
    error = null;
    busy = true;
    try {
      hits = (await api.search(q)).results;
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function attach(hit: SearchHit) {
    const app = v.tv?.app;
    if (!app) return;
    error = null;
    busy = true;
    try {
      const detail = await api.film(`tmdb:${hit.tmdb_id}`, {
        title: hit.title,
        year: hit.year,
        justwatch_id: hit.justwatch_id,
      });
      await api.attach(detail.film.id, app.id);
      searching = false;
      hits = null;
      query = '';
      await nowPlaying.refreshSessions();
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }

  async function resume(session: Session) {
    error = null;
    busy = true;
    try {
      const detail = await api.filmById(session.film_id);
      const plan = detail.plans.find((p) => p.service_id === session.service_id) ?? detail.plans[0];
      if (!plan) {
        error = `${session.title} is not streaming on your services.`;
        return;
      }
      await tv.play(session.film_id, plan, () => void nowPlaying.refreshSessions());
    } catch (e) {
      error = describe(e);
    } finally {
      busy = false;
    }
  }
</script>

{#if error}<div class="card error">{error}</div>{/if}
{#if nowPlaying.sessionsError}<div class="card error">{nowPlaying.sessionsError}</div>{/if}

{#if logging}
  {@const target = logging}
  <LogForm
    title={target.title}
    defaultDate={new Date(target.started_at).toLocaleDateString('en-CA')}
    submit={(body) => api.log(target.id, body)}
    ondone={logged}
  />
{/if}

<div class="card">
  <div class="row">
    {#if v.tv?.app}
      {#await tv.iconUrl(v.tv.app.id) then src}<img class="icon" {src} alt="" />{:catch}{/await}
    {/if}
    <div class="grow">
      <strong>{v.tv?.app?.name ?? 'TV'}</strong>
      <div class="muted">{status}</div>
    </div>
  </div>

  {#if v.matched && v.open}
    {@const film = v.open}
    <button type="button" class="film" onclick={() => onopen(film.film_id)}>
      {#if film.poster_url}<img class="poster" src={film.poster_url} alt="" />{/if}
      <span>
        <strong>{film.title}</strong>{#if film.year}<span class="muted">{` (${film.year})`}</span>{/if}
      </span>
    </button>
  {/if}

  {#if v.tv?.position_s != null}
    {@const pos = v.tv.position_s}
    {@const dur = v.tv.duration_s}
    {#if dur}<progress value={Math.min(1, pos / dur)}></progress>{/if}
    <div class="muted">
      {clock(pos)}{#if dur}{` / ${clock(dur)}`}{/if}
      {#if v.remaining_s !== null}{` · ${clock(v.remaining_s)} left`}{/if}
      {#if v.ends_at}{` · ends at ${clockTime(v.ends_at)}`}{/if}
    </div>
  {/if}

  <div class="row transport">
    {#each TRANSPORT as b (b.key)}
      <button type="button" title={b.title} disabled={!v.tv?.app} onclick={() => press(b.key)}>{b.label}</button>
    {/each}
  </div>
</div>

{#if v.open}
  {@const open = v.open}
  <div class="card">
    {#if !v.matched}
      <span>
        You started <strong>{open.title}</strong> on {new Date(open.started_at).toLocaleString()}
        {#if open.last_position_s !== null}
          (stopped at ~{clock(open.last_position_s)}{#if open.duration_s}{` of ${clock(open.duration_s)}`}{/if})
        {/if}
      </span>
    {/if}
    <div class="row">
      <button class="primary" onclick={() => (logging = open)}>Finished: log it</button>
      <button onclick={() => close(open, 'unfinished')}>Didn't finish</button>
      <button onclick={() => close(open, 'not_watched')}>Didn't watch</button>
    </div>
  </div>
{/if}

{#if v.can_attach}
  <div class="card">
    {#if !searching}
      <div class="row">
        <button type="button" onclick={() => (searching = true)}>What's this?</button>
        {#if v.open}<span class="muted">Attaching a film closes {v.open.title} as Didn't finish.</span>{/if}
      </div>
    {:else}
      <form class="row" onsubmit={search}>
        <input class="grow" placeholder="Which film is playing?" bind:value={query} required />
        <button class="primary" type="submit" disabled={busy}>Find</button>
        <button type="button" onclick={() => ((searching = false), (hits = null))}>Cancel</button>
      </form>
      {#if hits !== null}
        {#if hits.length === 0}
          <p class="muted">No films found</p>
        {:else}
          <div class="list">
            {#each hits as hit (hit.tmdb_id)}
              <FilmCard title={hit.title} year={hit.year} posterUrl={hit.poster_url} disabled={busy} onclick={() => attach(hit)} />
            {/each}
          </div>
        {/if}
      {/if}
    {/if}
  </div>
{/if}

{#if !v.media && v.resume}
  {@const last = v.resume}
  <div class="card row">
    <span class="grow">Last unfinished: <strong>{last.title}</strong></span>
    <button class="primary" disabled={busy || nowPlaying.tvDown} onclick={() => resume(last)}>Resume</button>
  </div>
{/if}

<style>
  .icon { height: 40px; border-radius: 6px; }
  .film { display: flex; gap: 0.75rem; align-items: center; text-align: left; background: none; border: 0; padding: 0; }
  .poster { width: 64px; aspect-ratio: 2 / 3; object-fit: cover; border-radius: 4px; }
  progress { width: 100%; height: 6px; accent-color: var(--accent); }
  .transport button { font-size: 1.2rem; min-width: 3rem; }
</style>
```

- [ ] **Step 2: Type check**

Run (in `frontend/`): `npm run check`
Expected: 0 errors.

- [ ] **Step 3: Commit**

```bash
git add frontend/src/lib/NowPlayingTab.svelte
git commit -m "feat(ui): Now Playing tab"
```

---

### Task 8: Wire the tab into the app; retire the old card and global prompt

**Files:**
- Modify: `frontend/src/App.svelte`
- Modify: `frontend/src/lib/Remote.svelte` (lines 5, 117)
- Delete: `frontend/src/lib/NowPlaying.svelte`
- Modify: `frontend/src/lib/api.ts` (`NowPlaying`, `RemoteContext`, `api.prompt`)
- Modify: `frontend/src/lib/tv.ts` (`nowPlaying`, lines 141-157)
- Modify: `frontend/src/lib/nowPlaying.ts` (`TvNow`), `frontend/src/lib/nowPlayingStore.svelte.ts` (`pollTv`)
- Test: `frontend/src/lib/tv.test.ts` (`nowPlaying matches the open session…`, ~line 145)

**Interfaces:**
- Consumes: `NowPlayingMini`, `NowPlayingTab`, `nowPlaying` store (Tasks 5–7).
- Produces: `NowPlaying = { app; state; position_s; duration_s }` (no `film`); `RemoteContext = { subscribed_channels: string[] }`; `api.prompt` removed. `TvNow` becomes an alias of `NowPlaying`.

- [ ] **Step 1: Update the failing test first** — in `tv.test.ts` replace the `nowPlaying matches the open session on channel id` test with:

```ts
  it('nowPlaying reads only the TV, never the session API', async () => {
    setTv();
    httpMock.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/query/active-app')) return { status: 200, text: '<active-app><app id="41468">Tubi</app></active-app>' };
      if (url.endsWith('/query/media-player')) return { status: 200, text: '<player state="play"><position>5000 ms</position><duration>90000 ms</duration></player>' };
      throw new Error('unexpected ' + url);
    });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    expect(await tv.nowPlaying()).toEqual({
      app: { id: '41468', name: 'Tubi' },
      state: 'play',
      position_s: 5,
      duration_s: 90,
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });
```

Run (in `frontend/`): `npx vitest run src/lib/tv.test.ts`
Expected: FAIL (`fetch` called for `/api/remote/context`; result has `film`).

- [ ] **Step 2: Contract changes**

`api.ts`: in `NowPlaying` delete the `film: …` line. Replace `RemoteContext` with:

```ts
export type RemoteContext = { subscribed_channels: string[] };
```

Delete the `prompt: () => call<Session | null>('GET', '/api/prompt'),` line.

`tv.ts`, replace the `nowPlaying` method:

```ts
  async nowPlaying(): Promise<NowPlaying> {
    if (!isNative()) return api.nowPlaying();
    return withTv(async (r) => {
      const [app, media] = await Promise.all([r.activeApp(), r.mediaPlayer()]);
      return {
        app: app ? { id: app.id, name: app.name } : null,
        state: media.state,
        position_s: media.position_s,
        duration_s: media.duration_s,
      };
    });
  },
```

`nowPlaying.ts`: replace the `TvNow` declaration and its comment with:

```ts
/** TV state only; the film comes from the session, never from the TV. */
export type TvNow = NowPlaying;
```

`nowPlayingStore.svelte.ts`, in `pollTv` replace the two lines inside `try` with:

```ts
      this.tvNow = await tv.nowPlaying();
```

- [ ] **Step 3: Remote tab** — in `Remote.svelte` delete `import NowPlaying from './NowPlaying.svelte';` and the `<NowPlaying full {tvDown} />` line. Delete `frontend/src/lib/NowPlaying.svelte`.

- [ ] **Step 4: App wiring** — in `App.svelte`:

Imports: replace `import NowPlaying from './lib/NowPlaying.svelte';` with:

```ts
  import NowPlayingMini from './lib/NowPlayingMini.svelte';
  import NowPlayingTab from './lib/NowPlayingTab.svelte';
  import { nowPlaying } from './lib/nowPlayingStore.svelte';
```

Delete `let prompt = $state<Session | null>(null);`.

`View` type: add `'nowplaying'`:

```ts
  type View = 'playlists' | 'diary' | 'lookup' | 'toutv' | 'recommended' | 'nowplaying' | 'remote' | 'settings';
```

After the `downMessage` derived, add:

```ts
  $effect(() => {
    nowPlaying.tvDown = tvDown;
  });
```

`refresh()` becomes:

```ts
  async function refresh() {
    try {
      await refreshTvStatus();
    } catch (e) {
      error = describe(e);
    }
  }
```

`close()`: replace `await refresh();` with `await nowPlaying.refreshSessions();`. `logged()`: replace `await refresh();` with `await nowPlaying.refreshSessions();`.

Markup: delete the whole `{:else if prompt && prompt.id !== current?.id}` branch (from that line through its closing `</div>` before `{/if}`), keeping `{#if logging} … {/if}`.

Nav: add before the Remote button:

```svelte
    <button class:primary={view === 'nowplaying'} onclick={() => go('nowplaying')}>Now Playing</button>
```

Replace `{#if view !== 'remote' && view !== 'settings'}<NowPlaying {tvDown} />{/if}` with:

```svelte
  {#if view !== 'nowplaying' && view !== 'settings'}<NowPlayingMini onopen={() => go('nowplaying')} />{/if}
```

In the view chain, replace `{#if view === 'remote'}` with:

```svelte
  {#if view === 'nowplaying'}
    <NowPlayingTab onopen={openFilm} />
  {:else if view === 'remote'}
```

If `Session` is now unused in `App.svelte`'s import list, `npm run check` says so; it is still used by `current`/`logging`, so it stays.

- [ ] **Step 5: Run the frontend checks**

Run (in `frontend/`): `npm run check && npm test`
Expected: 0 errors; all tests PASS.

- [ ] **Step 6: Commit**

```bash
git add -A frontend/src
git commit -m "feat(ui): Now Playing tab and mini strip replace the card and global prompt"
```

---

### Task 9: Remove the backend surface the frontend no longer uses

**Files:**
- Modify: `src/tvhub/core.py` (`prompt`, `remote_context`, `now_playing`)
- Modify: `src/tvhub/api.py` (`/api/prompt` route)
- Modify: `src/tvhub/cli/play.py` (`_prompt`)
- Test: `tests/test_core.py` (`test_prompt_and_close`), `tests/test_api.py` (`test_play_runs_verification_then_log`, `test_now_playing`), `tests/test_remote_mode.py` (`test_remote_context`)

**Interfaces:**
- Consumes: `Hub.current_sessions` (Task 1).
- Produces: `Hub.now_playing() -> {app, state, position_s, duration_s}`; `Hub.remote_context() -> {"subscribed_channels": [...]}`; no `Hub.prompt`, no `GET /api/prompt`.

- [ ] **Step 1: Update the tests first**

`tests/test_core.py`: rename `test_prompt_and_close` to `test_close_session` and replace `hub.prompt()` with `hub.current_sessions()["open"]` in its three asserts:

```python
def test_close_session(env) -> None:
    hub, *_ = env
    assert hub.current_sessions()["open"] is None
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    assert hub.current_sessions()["open"]["id"] == session_id
    assert hub.close(session_id, "unfinished")["status"] == "unfinished"
    assert hub.current_sessions()["open"] is None
    with pytest.raises(Conflict):
        hub.close(session_id, "not_watched")
    with pytest.raises(NotFound):
        hub.close(999, "not_watched")
```

`tests/test_api.py`, in `test_play_runs_verification_then_log`: replace `client.get("/api/prompt").json()["id"] == session_id` with `client.get("/api/sessions/current").json()["open"]["id"] == session_id`, and `client.get("/api/prompt").json() is None` with `client.get("/api/sessions/current").json()["open"] is None`. Then add at its end:

```python
    assert client.get("/api/prompt").status_code == 404
```

Replace `test_now_playing` with:

```python
def test_now_playing_reports_tv_state_only(setup) -> None:
    client, fake = setup
    assert client.get("/api/now-playing").json() == {
        "app": None, "state": "close", "position_s": None, "duration_s": None,
    }
    client.post(f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"})
    fake.state, fake.position_ms, fake.duration_ms = "play", 61_000, 6_799_000
    assert client.get("/api/now-playing").json() == {
        "app": {"id": "41468", "name": "Tubi - Free Movies & TV"},
        "state": "play", "position_s": 61, "duration_s": 6799,
    }
```

`tests/test_remote_mode.py`, replace `test_remote_context`:

```python
def test_remote_context(remote) -> None:
    hub, _ = remote
    hub.play(film_id(hub), "tubi", "deep_link")
    assert hub.remote_context() == {"subscribed_channels": ["41468"]}
```

Run: `uv run pytest tests/test_core.py tests/test_api.py tests/test_remote_mode.py -v`
Expected: FAIL (`/api/prompt` still 200; `film`/`open_session` keys present).

- [ ] **Step 2: Implement**

`src/tvhub/core.py`: delete the `prompt` method. Replace `remote_context` and `now_playing`:

```python
    def remote_context(self) -> dict:
        """Database facts the remote and Now Playing need: subscribed channels in configured order."""
        with self._db() as conn:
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

`src/tvhub/api.py`: delete the `@app.get("/api/prompt")` route (3 lines).

`src/tvhub/cli/play.py`, first line of `_prompt`:

```python
    session = make_hub(config).current_sessions()["open"]
```

- [ ] **Step 3: Run the backend suite**

Run: `uv run pytest`
Expected: all PASS.

- [ ] **Step 4: Commit**

```bash
git add src/tvhub/core.py src/tvhub/api.py src/tvhub/cli/play.py tests/test_core.py tests/test_api.py tests/test_remote_mode.py
git commit -m "refactor(api): drop /api/prompt and session data from now-playing"
```

---

### Task 10: Android volume buttons drive the TV

**Files:**
- Create: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/VolumeKeysPlugin.java`
- Modify: `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MainActivity.java`
- Create: `frontend/src/lib/volumeKeys.ts`
- Modify: `frontend/src/App.svelte`

**Interfaces:**
- Produces (JS): `listenVolumeKeys(press: (key: 'VolumeUp' | 'VolumeDown') => void): Promise<PluginListenerHandle>`, `captureVolumeKeys(on: boolean): Promise<void>`.
- Produces (native): plugin `VolumeKeys` with method `setCapture({on: boolean})` and event `volumeKey` `{key: 'VolumeUp' | 'VolumeDown'}`.

- [ ] **Step 1: Native plugin** — `VolumeKeysPlugin.java`:

```java
package ca.matthieugagne.tvhub;

import android.view.KeyEvent;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

/** Sends the phone's volume buttons to the web layer while capture is on (the TV is connected). */
@CapacitorPlugin(name = "VolumeKeys")
public class VolumeKeysPlugin extends Plugin {

    private volatile boolean capture = false;

    @PluginMethod
    public void setCapture(PluginCall call) {
        capture = Boolean.TRUE.equals(call.getBoolean("on", false));
        call.resolve();
    }

    /** True when the event was consumed, so the phone volume stays unchanged. */
    boolean handle(KeyEvent event) {
        int code = event.getKeyCode();
        if (!capture || (code != KeyEvent.KEYCODE_VOLUME_UP && code != KeyEvent.KEYCODE_VOLUME_DOWN)) {
            return false;
        }
        if (event.getAction() == KeyEvent.ACTION_DOWN) { // holding the button repeats ACTION_DOWN
            JSObject data = new JSObject();
            data.put("key", code == KeyEvent.KEYCODE_VOLUME_UP ? "VolumeUp" : "VolumeDown");
            notifyListeners("volumeKey", data);
        }
        return true;
    }
}
```

`MainActivity.java`:

```java
package ca.matthieugagne.tvhub;

import android.os.Bundle;
import android.view.KeyEvent;
import androidx.activity.EdgeToEdge;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.PluginHandle;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(VolumeKeysPlugin.class); // before super.onCreate, per Capacitor's local-plugin docs
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent event) {
        PluginHandle handle = getBridge() == null ? null : getBridge().getPlugin("VolumeKeys");
        if (handle != null && ((VolumeKeysPlugin) handle.getInstance()).handle(event)) {
            return true;
        }
        return super.dispatchKeyEvent(event);
    }
}
```

- [ ] **Step 2: JS binding** — `frontend/src/lib/volumeKeys.ts`:

```ts
import { registerPlugin, type PluginListenerHandle } from '@capacitor/core';

export type VolumeKey = 'VolumeUp' | 'VolumeDown';

interface VolumeKeysPlugin {
  setCapture(options: { on: boolean }): Promise<void>;
  addListener(event: 'volumeKey', fn: (data: { key: VolumeKey }) => void): Promise<PluginListenerHandle>;
}

const VolumeKeys = registerPlugin<VolumeKeysPlugin>('VolumeKeys');

/** Android app only: the phone's volume buttons call `press` while capture is on. */
export function listenVolumeKeys(press: (key: VolumeKey) => void): Promise<PluginListenerHandle> {
  return VolumeKeys.addListener('volumeKey', ({ key }) => press(key));
}

/** On only while the TV is connected; off, the buttons change the phone volume as usual. */
export function captureVolumeKeys(on: boolean): Promise<void> {
  return VolumeKeys.setCapture({ on });
}
```

- [ ] **Step 3: App wiring** — in `App.svelte` add the import:

```ts
  import { captureVolumeKeys, listenVolumeKeys } from './lib/volumeKeys';
```

After the `nowPlaying.tvDown` effect:

```ts
  $effect(() => {
    if (isNative()) void captureVolumeKeys(tvState === 'connected');
  });

  async function pressVolume(key: string) {
    try {
      await tv.press(key);
    } catch (e) {
      // Flipping the status turns capture off, so the next press changes the phone volume.
      if (e instanceof RokuControlDisabled) {
        tvState = 'control_disabled';
        tvDown = true;
      } else {
        tvState = 'unreachable';
        tvDown = true;
      }
    }
  }
```

In `onMount`, before `refresh();`:

```ts
    const volume = isNative() ? listenVolumeKeys((key) => void pressVolume(key)) : null;
```

and after `refresh();` add the cleanup return:

```ts
    return () => void volume?.then((h) => h.remove());
```

- [ ] **Step 4: Build**

Run (in `frontend/`): `npm run check && npm test && npm run build && npx cap sync android && cd android && ./gradlew assembleDebug`
Expected: check 0 errors, tests PASS, `BUILD SUCCESSFUL`.

- [ ] **Step 5: Commit**

```bash
git add frontend/android/app/src/main/java/ca/matthieugagne/tvhub/VolumeKeysPlugin.java frontend/android/app/src/main/java/ca/matthieugagne/tvhub/MainActivity.java frontend/src/lib/volumeKeys.ts frontend/src/App.svelte
git commit -m "feat(app): phone volume buttons control the TV while connected"
```

---

### Task 11: Runtime acceptance

No code. A failure here goes back to the task that owns the behaviour, then this task reruns from the top.

- [ ] **Step 1: Full checks.** `uv run pytest` and (in `frontend/`) `npm run check && npm test`. Expected: all green.
- [ ] **Step 2: Browser, tvhub-launched film.** Start the server (`uv run tvhub serve` or the project's usual command) and open the UI. Play a film from Lookup. On Lookup, the mini strip shows the title, Playing, time left, a ⏯ button and the open-session dot. Press ⏯ on the strip and the TV pauses. Tap the strip and the Now Playing tab opens, showing poster, title (year), progress, remaining time and "ends at" (within a minute of now + remaining). Pause from the tab; "ends at" disappears. Try instant replay and the scan buttons.
- [ ] **Step 3: Progress write-back.** With the film playing for at least 40 s, open `GET /api/sessions/current` in the browser. `open.last_position_s` is within 35 s of the TV's position.
- [ ] **Step 4: Attach and log.** Press Home on the TV and start a film from the TV itself in a subscribed app. The tab shows the app and "What's this?". Search, pick the film: the tab now shows it as matched. Press *Finished: log it*, save. The session block disappears and the entry appears in Diary.
- [ ] **Step 5: Resume.** Start any film, press *Didn't finish*, press Home on the TV. The tab shows "Last unfinished: <title>" with Resume. Press it and the film launches on its service.
- [ ] **Step 6: Unreachable.** Unplug the TV's network or stop the TV. The tab header says Unreachable, transport is disabled, and the session block and Resume still render.
- [ ] **Step 7: YouTube.** On the TV, open YouTube. The tab shows "What's this?" (YouTube is subscribed). If Task 3 Checkpoint C passed, a film with a YouTube plan in Lookup plays directly.
- [ ] **Step 8: Android app.** Install the debug APK on the phone (`adb install -r frontend/android/app/build/outputs/apk/debug/app-debug.apk`). With the TV connected, the phone's volume buttons change the TV volume and the phone's volume slider does not appear. Turn the TV's network off and press a volume button: the first press fails over (the header shows TV unreachable), and the next press changes the phone's volume. Also check the tab and mini strip on the phone.
