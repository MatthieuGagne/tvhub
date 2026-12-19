# tvhub — Android app (no terminal)

Date: 2026-12-17
Status: approved in brainstorming; revised 2026-12-18 after Letterboxd
independence (#54)

## 1. Purpose

Use tvhub on the Android phone as an installed app, with no terminal (no
Termux) and nothing running at home except the TV.

- Only the phone needs to be running; there is no always-on home machine.
- The PC app keeps working against the same data.
- Letterboxd stays on the PC. The cloud backend never runs `lbd`; diary entries
  logged on the phone wait in Turso as `pending` until the PC syncs them.
- Free tier hosting.

Out of scope: Play Store publishing, iOS, offline mode, more than one user,
moving the database off Turso, Kotlin/Java code of our own.

## 2. Evidence from the exploration session (2026-12-17)

Measured on the Pixel 9 (Android 17) with a throwaway Capacitor 9 app, against
the 65" Sharp Roku TV (Roku OS 16.0.4, model 7209X) at `192.168.1.66`:

- Direct HTTP from the app (`CapacitorHttp`) to `:8060/query/device-info`
  returns 200.
- The Roku advertises mDNS services `_airplay._tcp` (TXT `integrator=Roku`,
  `manufacturer=Sharp`), `_display._tcp` and `_spotify-connect._tcp`. It does
  not advertise `_roku._tcp` or `_roku-rcp._tcp`.
- `@mhaberler/capacitor-zeroconf-nsd` 5.1.1 finds the Roku via `_airplay._tcp`
  within about 0.2 s. Results arrive only through the `watch()` callback, not
  the `discover` event.
- `capacitor-udp-socket` 7.0.0 is unusable for SSDP: it does not build on
  Capacitor 9 unpatched (`proguard-android.txt`), `create()` without
  `properties` throws, and `bind()` never resolves once local network access is
  granted.
- Android 17 local network protection: with `targetSdk 37` and no grant, both
  HTTP to the Roku and mDNS fail. With `targetSdk 36` and **no**
  `ACCESS_LOCAL_NETWORK` in the manifest, the permission is granted implicitly
  and both work with no prompt. Declaring the permission at target 36 blocks
  access.
- Capacitor 9's generated `app/build.gradle` has no `targetSdkVersion` line, so
  the target defaults to `compileSdk` (37) regardless of `variables.gradle`.
- The home Wi‑Fi intermittently drops traffic between the PC and other devices
  (PC IP changed from `.64` to `.65`; PC → Roku and phone → PC timed out while
  phone → Roku worked). The phone → Roku path worked in every test.
- The Turso database is in `aws-ca-central-1` (Montreal).

Since then (2026-12-18, #54): Letterboxd's Cloudflare blocks GitHub-hosted
runners, so the weekly sync Action was removed (`13c2207`). Datacenter IPs such
as Cloud Run's are assumed blocked too; nothing in this design calls Letterboxd
from the cloud.

## 3. Architecture

```mermaid
flowchart LR
  phone[Android app<br/>Capacitor + Svelte] -->|HTTPS + token| cloud[tvhub backend<br/>Cloud Run, Montreal]
  cloud --> turso[(Turso DB<br/>aws-ca-central-1)]
  pc[PC app<br/>local backend] --> turso
  phone -->|ECP :8060, home Wi‑Fi| roku[Roku]
  pc -->|ECP :8060| roku
  cloud --> tmdb[TMDB, JustWatch, DeepSeek]
  pc -->|lbd, on demand| lb[Letterboxd]
```

- **Cloud backend:** the existing FastAPI app, in a container on Google Cloud
  Run, region `northamerica-northeast1`, using the existing Turso configuration.
- **Android app:** the existing Svelte frontend wrapped in Capacitor 9. Talks to
  the cloud backend for data and to the Roku directly for TV control.
- **PC app:** unchanged; runs its own backend against Turso and controls the
  Roku directly.

The rule: the backend decides *what* to play; whoever is on the home network
*does* it on the TV.

## 4. Backend changes

### 4.1 Remote Roku mode

A config setting selects how the backend uses the Roku:

- `direct` (default, current behaviour): the backend calls the Roku.
- `remote` (Cloud Run): the backend never contacts the Roku.

In `remote` mode:

| Endpoint | Behaviour |
|---|---|
| `POST /api/films/{id}/play` | Resolves the film, picks the service and creates the session as today, then returns the ECP action (`channel_id` and launch params) in the response instead of launching |
| `POST /api/toutv/titles/{kind}/{slug}/launch` | Returns the ECP action instead of launching |
| `/api/remote/key`, `/api/remote/apps`, `/api/remote/apps/{id}/icon`, `/api/remote/apps/{id}/launch`, `/api/now-playing` | Disabled (the app calls the Roku itself) |
| `GET /api/health` | Does not probe the TV |

In `direct` mode the play and launch responses keep their current shape.

### 4.2 Authentication

- One shared bearer token, configured on the backend.
- When a token is configured, every `/api/*` request without it gets `401`.
  With no token configured (the PC app), no check is made.

### 4.3 Packaging

- A `Dockerfile`: Python 3.13, dependencies via uv, `tvhub serve`. No `lbd`.
- The container's file system is ephemeral; the embedded Turso replica is
  rebuilt on each cold start.

### 4.4 Letterboxd and TMDB

- The cloud config has no `[letterboxd]` section, so sync is off there:
  `GET /api/letterboxd/status` reports `enabled: false` and
  `POST /api/letterboxd/sync` returns the existing `409 sync_disabled`.
- Film details come from TMDB, so the backend needs `TMDB_API_KEY`.
- The diary card says entries are copied when the PC syncs, not "every Monday"
  (that Action no longer exists).

## 5. Android app

### 5.1 Shell

- Capacitor 9 project wrapping `frontend/dist`.
- `targetSdk 36`, set explicitly with `targetSdkVersion` in
  `android/app/build.gradle`. `ACCESS_LOCAL_NETWORK` is **not** declared.
- Cleartext HTTP allowed (the Roku's ECP is plain HTTP); `CapacitorHttp`
  enabled.

### 5.2 Frontend changes

- `api.ts`: configurable backend base URL and the bearer token on every
  request.
- A settings screen: backend URL, token, selected TV, "Find TV" button, and a
  manual IP field as a last resort. Values are stored on the phone.
- In the app, Remote, Now Playing, Play and Tou.tv launch use the TypeScript
  Roku client. In the PC browser they keep using the backend endpoints.

### 5.3 TypeScript Roku client

A port of `roku.py` over `CapacitorHttp`: keypress, launch (with params), app
list, app icon, active app, media player state, device info.

### 5.4 Discovery

1. **mDNS (primary):** watch `_airplay._tcp` through
   `@mhaberler/capacitor-zeroconf-nsd`, keep services whose TXT record has
   `integrator=Roku`, and confirm each address with `/query/device-info` on
   port 8060.
2. **Subnet scan (fallback):** if mDNS finds nothing within a few seconds,
   probe `:8060/query/device-info` across the /24, starting with the last known
   Roku's subnet, about 64 requests in parallel with a short timeout.

- If several Rokus are found, the user picks one by its device-info name.
- The chosen IP is cached. Discovery runs on first launch, again automatically
  when the cached IP stops answering, and from "Find TV" in settings.
- If the zeroconf plugin needs the `proguard-android.txt` →
  `proguard-android-optimize.txt` patch to build, apply it with `patch-package`.

## 6. Error handling

| Situation | Behaviour |
|---|---|
| Roku unreachable / not on home Wi‑Fi | Play still records the session. The app shows the existing "TV unreachable" message; Remote, Now Playing and Tou.tv launch are disabled |
| Cached Roku IP stale | One automatic re-discovery and one retry; then "TV unreachable" |
| Backend cold start | Spinner; request timeout 15 s |
| Backend unreachable | Error banner reads "Server unreachable" instead of "Failed to fetch" |
| Missing or wrong token (`401`) | Open the settings screen |
| Turso unreachable | Existing `503 db_unreachable` |
| Letterboxd sync on the phone | No "Sync now" button (`enabled: false`); the diary card shows how many entries wait for the PC |

## 7. Deployment and distribution

- **Backend:**
  - A GitHub Actions workflow builds the image and deploys to Cloud Run on
    every push to `master`.
  - Settings: minimum instances 0, CPU allocated only during requests, 1 vCPU,
    512 MiB.
  - The Turso token, the DeepSeek key, the TMDB key and the app token come
    from Secret Manager.
- **APK:**
  - A GitHub Actions workflow builds the APK with a fixed signing key stored
    as a GitHub secret, and attaches it to a GitHub Release.
  - Installed by downloading it on the phone; later releases install as
    updates over it.
- **One-time setup by the user:** GCP project with billing enabled and a budget
  alert, and the Cloud Run, Artifact Registry, Cloud Build and Secret Manager
  APIs enabled.

## 8. Testing

- **Backend (pytest):** remote mode returns the ECP action from play and
  Tou.tv launch and never calls the Roku; the remote and now-playing endpoints
  are disabled in remote mode; the token middleware rejects requests without
  the token, accepts them with it, and does nothing when no token is
  configured.
- **Frontend:** `svelte-check`; unit tests for the Roku client's XML parsing
  and the discovery filter (`integrator=Roku`, port 8060 confirmation) using
  fake HTTP and mDNS results.
- **On the device (required before done):** install the release APK on the
  Pixel 9 and confirm discovery finds the Sharp Roku, a remote key works, Play
  launches a film and records the session, and the app shows "TV unreachable"
  when off home Wi‑Fi.

## 9. Risks

- **The implicit local network grant at `targetSdk 36` is temporary** per
  Google. Moving to 37 later needs either the runtime permission or the NSD
  system picker (`FLAG_SHOW_PICKER`), both of which need native code.
- **mDNS discovery depends on AirPlay being enabled on the Roku.** The subnet
  scan covers Rokus without it.
- **Cloud Run free tier** limits are taken from memory and were not checked
  during the session; verify at setup.
- **The PC app's TV control stays unreliable** until the home Wi‑Fi issue in §2
  is fixed; that fix is outside this design.
- **Letterboxd lags while the PC is off.** Entries logged on the phone reach
  Letterboxd only at the PC's next sync (startup or "Sync now").
