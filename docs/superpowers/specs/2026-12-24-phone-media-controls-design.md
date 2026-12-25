# tvhub: phone media controls for what's playing on the TV (#171)

## Goal

While the TV is playing, the phone's quick-settings panel and lock screen show a media card for it: title, artwork, play/pause, back and forward, a progress bar, and TV volume on the phone's volume buttons. It looks like the card Pocket Casts shows when it casts. The card keeps working after tvhub is closed.

## Decisions

| Question | Decision |
|---|---|
| When the card shows | Whenever the TV is playing, paused or buffering in **any** app, not only tvhub sessions |
| Title | The matched film; otherwise the Roku app name ("Netflix") |
| Start | Only while tvhub is open (Android 12+ blocks starting a foreground service from the background) |
| Lifetime | Survives leaving or swiping away the app. Stops on TV standby, after 30 s unreachable, or after 2 min on the TV's Home screen / with no media |
| Dismiss | Hides the card until the TV leaves the media state **or** tvhub comes to the foreground again |
| Back / Forward | `InstantReplay` (~10 s back) / `Fwd` (scan; Play resumes) |
| Volume | Phone volume buttons send `VolumeUp`/`VolumeDown` while the card is up, including with the screen locked |
| Tap | Opens tvhub on Now Playing |
| Artwork | Matched: the TMDB backdrop, else the poster when TMDB has no backdrop. Not matched: the Roku app icon |
| Backdrops | Fetched lazily: the backend gets a film's backdrop from TMDB the first time it is the open session, and stores it |
| Where the work happens | Approach A: the app gives the service the TV IP and the open session; the service polls the Roku itself |

Rejected approaches:

- **B, all native:** the service also calls `/api/sessions/current`. It never goes stale, but it copies the API client into Java and puts the app token in a second place.
- **C, keep the JS poller running in the background:** this has the least Java, but Android WebView throttles timers in hidden pages, so the card would lag or freeze. The store also deliberately skips polls while `document.hidden`.

## Architecture

```mermaid
flowchart LR
  subgraph WebView["App (TypeScript)"]
    Store["nowPlayingStore<br/>(existing 2 s poll)"] --> MC["mediaControls.ts"]
  end
  MC -->|"sync(ip, media) · update(session)"| Plugin["MediaControlsPlugin"]
  Plugin --> Svc["MediaControlsService<br/>(foreground service)"]
  Svc -->|"poll every 2 s"| Roku[(Roku ECP)]
  Svc --> Sess["MediaSession<br/>(remote playback)"]
  Sess --> Card["Quick settings / lock screen card"]
  Card -->|"Play · InstantReplay · Fwd · volume"| Svc
  Svc -->|keypress| Roku
  Card -->|tap| App["MainActivity → Now Playing"]
```

### Native units

These are new Java files in `frontend/android/app/src/main/java/ca/matthieugagne/tvhub/`, in the style of `VolumeKeysPlugin`.

| Unit | Job | Depends on |
|---|---|---|
| `MediaControlsPlugin` | Capacitor plugin. Methods `sync({ip, media})`, `update({session})`, plus an `openNowPlaying` event (retained until the app listens, so a cold start from the card still gets it). Owns the `dismissed` flag: it is cleared by `sync` with `media: false` and in `handleOnResume` | Capacitor |
| `MediaControlsService` | Foreground service (`foregroundServiceType="mediaPlayback"`, `START_NOT_STICKY`, `stopWithTask=false`). Owns the poll loop, the `MediaSessionCompat` and the `MediaStyle` notification | `EcpClient`, `CardState` |
| `EcpClient` | Roku HTTP client: `powerMode()` (`/query/device-info`), `activeApp()`, `mediaPlayer()`, `keypress(key)`, `icon(appId)` | `HttpURLConnection`, an XML parser |
| `CardState` | Pure: (TV snapshot, last session, clock, lifecycle state) → the card's contents or "hide/stop". Holds the lifecycle rules below | none |

Android setup:

- **Dependency:** `androidx.media:media`, which provides `MediaSessionCompat`, `VolumeProviderCompat` and `NotificationCompat.MediaStyle`.
- **Manifest:** the service, plus `FOREGROUND_SERVICE` and `FOREGROUND_SERVICE_MEDIA_PLAYBACK`. `mediaPlayback` needs no extra Wi‑Fi or Bluetooth permission and is the type the system media card expects.
- **No new permission prompt:** media-session notifications are exempt from `POST_NOTIFICATIONS`.
- **Session playback:** `setPlaybackToRemote(VolumeProviderCompat)`, which gives the cast-style card and sends the volume keys to the TV while the app is closed.
- **Volume while the app is open:** `MainActivity.dispatchKeyEvent` already consumes the volume keys through `VolumeKeysPlugin`, so they are never sent twice.

### App units

- **`frontend/src/lib/mediaControls.ts`:** a `registerPlugin` wrapper, like `volumeKeys.ts`. Every call is a no-op outside the Android app (`isNative()`).
- **`nowPlayingStore`:**
  - After each successful foreground poll: `sync(ip, media)`, where `media` is the view's `media` flag (play, pause or buffer).
  - With `media: true` and not dismissed, the plugin starts the service, or passes it the new IP if it's already running.
  - With `media: false`, the plugin only clears `dismissed`. The service runs its own linger and stop rules.
  - After each session refresh: `update(session)`.
  - The session payload is `{title, year, poster_url, backdrop_url, channel_id, runtime}`, or `null` when nothing is open.
  - The decision is a pure function, tested with vitest.
- **`tv.ts`:** exposes the cached IP of the chosen TV (`currentIp()`), so `sync` always passes the IP the last poll used.
- **Opening Now Playing:** the app listens for the plugin's `openNowPlaying` event and navigates to the Now Playing tab.

### Backend: lazy backdrops

- **Schema:** `film.backdrop_url TEXT`, added by migration v14. `NULL` means not fetched yet; `''` means TMDB has no backdrop, so tvhub never asks again.
- **TMDB:** `TmdbDetails.backdrop_url` comes from `backdrop_path` at size `w780` (`https://image.tmdb.org/t/p/w780…`).
- **Lookup:** `Hub.current_sessions`: when the open session's film has a `tmdb_id` and `backdrop_url IS NULL`, it calls `tmdb.details` once outside the DB transaction, then stores the backdrop (or `''`). A TMDB error stores nothing, so the next refresh tries again. A missing API key raises `TmdbUnavailable` without a network call.
- **API:** every session row (`_SESSION_SELECT`) returns `backdrop_url`, with `''` mapped to `null`. The frontend `Session` type gains `backdrop_url: string | null`.

## Data flow

| Data | Source | Refresh |
|---|---|---|
| TV IP | the app, in `sync()` | every foreground poll (2 s) |
| Film (`title`, `year`, `poster_url`, `backdrop_url`, `channel_id`, `runtime`) | the app, in `update()` | every session refresh (10 s) while the app is open. With the app closed, the service keeps the last value |
| Power mode, active app, state, position, duration | the service's own ECP poll | every 2 s, and again right after a button press |

Each service poll:

1. **Power check:** `device-info` → `power-mode`. Anything other than `PowerOn` means standby: stop. This is the same rule as `tv.statusOf`.
2. **Read state:** `active-app` and `media-player`.
3. **Build the card** with `CardState`:
   - **Matched** (the session's `channel_id` = the active app's id): title = the film, subtitle = `year · app name`, artwork = `backdrop_url`, else `poster_url`.
   - **Not matched:** title = the app name, subtitle = "On the TV", artwork = the Roku app icon (`/query/icon/{id}`).
   - **Playback state:** `play` → playing, `pause` → paused, `buffer` → buffering. Position and duration drive a display-only progress bar.
   - **Ad:** matched, and the stream's duration is under half the film's runtime (the same rule as `deriveNow`). The subtitle becomes "Ad" and the progress bar is hidden.
4. **Push the card:** update the `MediaSession` metadata and playback state only when something changed. Artwork is downloaded once per poster URL or app id and kept in memory.

Buttons:

| Card control | ECP key |
|---|---|
| Play/Pause | `Play` (toggles) |
| Back | `InstantReplay` |
| Forward | `Fwd` |
| Volume up/down | `VolumeUp` / `VolumeDown` |

A tap on the card opens `MainActivity` with an extra. The plugin turns it into the `openNowPlaying` event, and the app shows Now Playing.

## Lifecycle

```mermaid
stateDiagram-v2
  [*] --> Off
  Off --> Showing: app sees media → sync(ip, media=true)
  Showing --> Showing: poll OK, still media
  Showing --> Lingering: TV Home screen / app without media
  Lingering --> Showing: media again within 2 min
  Lingering --> Off: 2 min without media
  Showing --> Off: standby
  Showing --> Off: unreachable for 30 s
  Showing --> Dismissed: user dismisses the card
  Dismissed --> Off: TV leaves the media state, or tvhub comes to the foreground
```

- **The card stays while the app is closed:** swiping tvhub away from Recents does not stop the service (`stopWithTask=false`).
- **Dismissing:** Android allows it only while paused. The notification's delete intent stops the service and sets the plugin's `dismissed` flag (a static field, so it lives as long as the process). While the flag is set, `sync(media: true)` does nothing.
  - The flag clears on `sync(media: false)`, which means the app saw the TV leave the media state.
  - It also clears in `MediaControlsPlugin.handleOnResume`, so opening tvhub brings the card back on its next poll.
  - While tvhub is closed, nothing watches the TV for a dismissed card. That's fine, because reopening tvhub clears the flag anyway.
- **Pulling down the shade over the open app** does not pause the activity. A dismissal made there therefore holds until you actually leave tvhub and come back.
- **Polling twice:** with the app open, both the app and the service poll the Roku. That's two light HTTP requests every 2 s on the home network, accepted so the two stay independent.

## Error handling

| Case | Behavior |
|---|---|
| One poll times out | The card keeps its last state |
| Failures for 30 s in a row (left Wi‑Fi, TV unplugged, IP changed) | The service stops |
| ECP 403 (control by mobile apps disabled) | The service stops. The app shows its existing `control_disabled` banner |
| A button press fails | Ignored. The next poll shows the real state |
| Poster or icon download fails | The card has no artwork. It retries when the URL or app changes |
| The service is killed for memory | It is not restarted (`START_NOT_STICKY`). The next time the app is opened with media playing, it starts again |
| IP changed after DHCP | The service stops after 30 s. The app re-discovers the TV (`withTv`) and its next `sync` passes the new IP |

## Testing

- **pytest:** migration v14, `TmdbDetails.backdrop_url`, and `current_sessions` fetching once, storing `''` when TMDB has none, and retrying after a TMDB error.
- **JUnit** (`app/src/test`, JUnit is already a dependency):
  - `CardState`: matched and not matched, backdrop then poster then icon, ad, buffering, the 2-minute linger then stop, standby, control disabled, 30 s unreachable.
  - The `dismissed` flag is checked on the device (check 7). It is a static field read by plugin plumbing, with no logic worth a unit test.
  - `EcpClient` XML parsing, against fixtures captured from the real Roku.
- **Vitest:** the store's sync/update payload function (view + sessions → `{media}` and the session payload).
- **On the device:** build a debug APK, install it with `pwsh frontend/scripts/emulator.ps1 -Apk <path>` (or `adb install` on the Pixel over USB), use the real Roku, and verify with `adb` screenshots and `dumpsys media_session`:
  1. Start a film and lock the phone: the card shows the backdrop (or the poster), title and progress.
  2. Play/Pause, Back and Forward work on the TV.
  3. The volume buttons change the TV's volume with the screen locked.
  4. Swipe tvhub away from Recents: the card stays and keeps updating.
  5. TV to standby: the card is gone within about 2 s.
  6. TV to the Home screen: the card is gone after 2 min.
  7. Dismiss the card while paused, then open tvhub: the card comes back.
  8. Media in an app tvhub didn't launch: the card shows the app name and icon.

## Out of scope

- Dragging the progress bar: ECP has no command to jump to a given time.
- Writing session progress from the service: the app keeps doing it while it's open.
- Starting without opening the app (at boot, or by detecting playback in the background): Android blocks starting a foreground service from the background.
- Showing music cast from the phone (#133).
