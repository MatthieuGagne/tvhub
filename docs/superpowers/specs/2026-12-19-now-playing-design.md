# tvhub — Now Playing section (#57)

## Problem

The Now Playing card (`frontend/src/lib/NowPlaying.svelte`) is a status line
("Prime Video · Playing · 12:52"):

- It names the film only when tvhub launched the session: the latest open session's
  service channel must equal the active Roku app. Content started on the TV shows the
  app name; Roku ECP exposes no title.
- The match is implemented twice: `Hub.now_playing` (`src/tvhub/core.py`) and the
  native path `tv.nowPlaying` (`frontend/src/lib/tv.ts`).
- The mini card shows only while media is playing, paused or buffering.
- Closing a session to the diary lives in a separate global "You started X" prompt
  card in `App.svelte`.
- Session progress is written once, at the launch check, so "stopped at ~X" is stale.

## Goal

Now Playing becomes its own section that does three jobs equally: tie what is on the
TV to a film and close it out to the diary (session hub), control playback (quick
control), and show film and time information at a glance (glanceable info).

## Scope

In scope:
- A Now Playing tab, and a mini strip on the other views.
- Transport controls in the tab and a play/pause button in the mini strip.
- Manually attaching a film when tvhub did not launch it, creating a real session.
- Moving the "You started X" prompt into the tab.
- Resume shortcut for the last unfinished session.
- Progress write-back while a matched film plays.
- Android app: the phone's hardware volume buttons control the TV volume.
- A YouTube service rule, subscribed in the config.

Out of scope:
- Seeking to a position: ECP has no absolute seek.
- Identifying content tvhub did not launch automatically: ECP exposes no title.
- Attaching a film to an app that is not a subscribed service.

## Layout

### Nav

A new **Now Playing** tab. `NowPlaying.svelte` is replaced by two components,
`NowPlayingTab.svelte` and `NowPlayingMini.svelte`. The Remote tab loses its embedded
full card and keeps only keypad and apps. The global prompt card is removed from
`App.svelte`.

### Now Playing tab

Top to bottom:

1. **Header**: app icon, app name and TV state: Playing, Paused, Buffering, Open (an
   app without media), Home (no active app), or Unreachable. ECP does not distinguish
   a TV in standby from one on the home screen, so there is no separate "Off".
2. **Film block** (when a film is matched): poster, title, year. Tapping it opens the
   existing film screen (the Lookup detail view, through `App.svelte`'s `openFilm`).
3. **Progress** (when the TV reports a position): a progress bar, `position / duration`,
   time remaining, and "ends at HH:MM" (now + remaining). "Ends at" shows only while
   playing; paused or buffering, it keeps moving.
4. **Transport**: instant replay, rewind scan, play/pause, fast-forward scan, sending the
   ECP keys `InstantReplay`, `Rev`, `Play`, `Fwd` through `tv.press`, so the browser and
   the Android app behave alike. Disabled when the TV is unreachable.
5. **Session block**, one of:
   - Open session matches what is playing: *Finished: log it*, *Didn't finish*,
     *Didn't watch*.
   - Open session exists but does not match (other app, or TV idle): "You started X on
     <date>, stopped at ~Y of Z" and the same three buttons.
   - Otherwise: nothing.
   Separately, when nothing is matched and the active app is a subscribed service, a
   **What's this?** button opens film search; picking a film attaches it. With an
   unmatched open session, the button notes that attaching closes it as *Didn't finish*.
6. **Resume** (when no media is playing): shown when the most recently closed session
   is `unfinished`, so a film finished or abandoned since is not offered. Relaunches it
   through the normal `tv.play` flow on the same service. The streaming app restores
   its own position.

*Finished: log it* opens the existing `LogForm` inside the tab.

### Mini strip

Shown on every view except Now Playing and Settings, while media is playing, paused or
buffering, or while a session is open. Shows the title (or the app name), the state,
the time remaining, a dot badge when a session is open, and one play/pause button.
Tapping the strip outside the button opens the Now Playing tab.

## Data flow

### TV state

`NowPlaying` drops `film`. `Hub.now_playing` and the native `tv.nowPlaying` return only
`{app, state, position_s, duration_s}`; neither reads sessions. `remote_context()` drops
`open_session`; `subscribed_channels` stays for `remote_apps` and the client.

### Session state

`GET /api/prompt` is replaced by `GET /api/sessions/current`:

```json
{ "open": Session | null, "resume": Session | null }
```

- `open`: the latest session with status `playing`.
- `resume`: the most recently started closed session (status other than `playing`)
  when its status is `unfinished`; otherwise null.
- `Session` gains `year` (from `film`) and `channel_id` (the service's Roku channel),
  added to `_SESSION_SELECT`.

### Client join

One shared store (`nowPlaying.ts`, pure derivation tested separately from the Svelte
components) feeds both the tab and the mini strip, with a single poll loop:

- TV state every 2 s while the document is visible and the TV is not down (today's
  cadence).
- Session state every 10 s, and immediately after any session action.
- Derived:
  - `matched = open !== null && app !== null && open.channel_id === app.id`
  - `remaining_s = duration_s - position_s` when both are known
  - `ends_at = now + remaining_s` while the state is `play`, otherwise null
  - `can_attach = !matched && app !== null && app.id ∈ subscribed_channels`
- The client knows `subscribed_channels` from `GET /api/remote/context`.

### New endpoints

| Endpoint | Behaviour | Errors |
|---|---|---|
| `POST /api/sessions/attach` `{film_id, channel_id}` | Finds the subscribed service whose channel is `channel_id`. Closes any open session as `unfinished`. Creates a session with `plan='open'`, `launch_check='ok'`, `started_at=now`. Returns the new session. | 404 unknown film; 409 when no subscribed service has that channel |
| `POST /api/sessions/{id}/progress` `{position_s, duration_s}` | Calls `library.update_session_progress`. | 404 unknown session; 409 session not open |

Both touch only the database, so they work in direct and remote (Android) modes.
No schema change: `plan='open'` already exists, and `launch_check='ok'` records that
there is nothing to verify.

### Attach search

"What's this?" reuses the Lookup search (`api.search`, `resolve_ref`), so a film not yet
in the library is created the same way as in Lookup.

### Progress write-back

While `matched` and the state is `play` or `pause`, the store posts progress at most
every 30 s, and once on each state change. Failures are dropped; the next tick retries.

### Ads

Added after runtime acceptance (2026-12-19). ECP has no ad flag. On the live TV, a Tubi
pre-roll reported `duration` 15–22 s against the film's 5,449 s (TMDB runtime 91 min). So
sessions carry the film's `runtime` (minutes), and the view is an **ad** when the session is
matched, its runtime is known, and the TV's `duration_s` is under half the runtime in
seconds. While it is an ad:

- The strip and the tab show the state as **Ad** (time left is the ad's own).
- "Ends at" is hidden.
- Progress is not written back. Otherwise an ad's position and duration would replace the film's.

With no runtime, or no match, nothing changes.

## Android volume buttons

While the app is in the foreground and the TV status is `connected`, the phone's
Volume Up and Volume Down buttons send ECP `VolumeUp` and `VolumeDown` and the phone
volume does not change. In any other TV status the buttons behave normally.

- `MainActivity.dispatchKeyEvent` consumes `KEYCODE_VOLUME_UP` and
  `KEYCODE_VOLUME_DOWN` only while capture is on, and emits a `volumeKey` event through
  a small in-app Capacitor plugin.
- The web layer turns capture on and off as the TV status changes, so the fallback to
  phone volume is decided natively without a round-trip.
- The web layer sends the key with the existing native Roku client.
- Browser: no change; a browser cannot capture the hardware buttons.

## YouTube service

A new `ServiceRule` in `src/tvhub/resolver.py`, and `youtube` added to the configured
`services` list:

- `id="youtube"`, `name="YouTube"`, `channel_id="837"`, `app_name_re=r"^YouTube$"`.
  The channel id and app name are confirmed against the TV's `/query/apps` before
  merging.
- `offer_service_re` matches JustWatch CA's free YouTube package. The exact
  `technicalName` is taken from a live JustWatch response. Rentals and purchases are
  already excluded by `PLAYABLE_MONETIZATION`.
- Deep link: tested on the TV. If launching with `contentId=<videoId>` plays the video,
  `url_re` captures the id from `youtube.com/watch?v=<id>`; otherwise `url_re=r"(?!)"`
  (open-channel only). Either way the rule carries a dated comment with the result,
  as the existing rules do.

## Error handling

- **TV unreachable or down**: the tab still shows the session block and Resume, which
  come from the database; the header shows Unreachable; transport buttons are
  disabled. The mini strip shows only when a session is open.
- **Transport or volume key fails**: an inline one-line error in the tab; the mini
  strip's play/pause button shows an error state. No retry: the next poll shows the
  real state.
- **Attach 409**: does not happen in normal use, because the button renders only for
  subscribed channels. If it does, the tab shows the error message.
- **Session-state fetch fails**: keep the last known value and show the error on the
  tab's error line. The mini strip keeps the last known value silently.
- **Progress write fails**: ignored; the next tick retries.

## Testing

- **pytest**
  - `tests/test_core.py`, `tests/test_api.py`:
    - attach creates an open session with `plan='open'`, `launch_check='ok'`
    - attach closes a previously open session as `unfinished`
    - attach returns 409 for a channel with no subscribed service, 404 for an unknown film
    - progress updates an open session; 404 unknown; 409 closed
    - `sessions/current` returns `open` and `resume`, with `year` and `channel_id`
    - now-playing no longer returns `film`
  - `tests/test_remote_mode.py`: attach and progress work in remote mode.
  - `tests/test_resolver.py`: a YouTube JustWatch offer maps to the `youtube` rule.
  - Existing assertions on now-playing `film`, `open_session` and `/api/prompt` are
    updated or removed.
- **vitest**
  - `nowPlaying.test.ts`: `matched`, `remaining_s`, `ends_at` (null unless playing),
    `can_attach`, and the 30 s progress throttle (a pure function of the current time,
    so no fake timers). Time values use tolerance-based assertions.
  - `tv.test.ts`: native `nowPlaying` no longer calls `remoteContext`.
- **Static**: `npm run check`.
- **Runtime acceptance** (required before merge)
  - Browser against the real TV: launch a film from tvhub; the tab shows it matched,
    with remaining time and ends-at. Start a film on the TV itself, attach it, log it to
    the diary. Play/pause, instant replay and scan work from the tab; play/pause works
    from the mini strip.
  - YouTube: confirm the channel id, then the deep-link result.
  - Android app on the phone: the volume buttons change the TV volume while connected,
    and the phone volume again when the TV is unreachable.
