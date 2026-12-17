# tvhub — design

Date: 2026-12-16
Status: approved in brainstorming; awaiting written-spec review

## 1. Purpose

A personal web app to manage TV movie viewing:

- Keep movie playlists (owned by the app, seeded from Letterboxd).
- Start a movie on the Sharp Roku TV from the phone or PC, deep-linking into the
  streaming service that carries it.
- Control the TV (full remote + now-playing panel).
- Log, rate and review watched films on Letterboxd, and keep a local copy of the diary.

Primary services: Tubi, Prime Video, Crave (standalone Crave Roku app). Others
(Netflix, YouTube, Apple TV, …) are supported through the same service table.

Out of scope for this spec: native Android app (the JSON API is designed so one can be
added later), local media servers (Plex/Jellyfin/Emby), editing or deleting existing
Letterboxd diary entries, multi-user access, authentication.

## 2. Architecture

```mermaid
flowchart LR
  Phone[Phone / PC browser<br/>Svelte PWA] -->|JSON API| API[FastAPI app<br/>on Windows PC]
  API --> DB[(SQLite<br/>tvhub.db)]
  API --> LB[letterboxd module] -->|subprocess, JSON| LBD[lbd CLI] --> LBX[(letterboxd.com)]
  API --> RK[roku module] -->|HTTP :8060| TV[Sharp Roku TV]
  API --> JW[justwatch module] -->|HTTPS GraphQL| JWA[(apis.justwatch.com)]
  API --> RS[resolver module]
  RS --> RK
```

- **Backend:** Python, FastAPI, SQLite. One process on the user's Windows PC, bound to
  the LAN, with a Windows Firewall rule for its port. Started by a script or a login task.
- **Frontend:** Svelte + Vite, built to static files served by FastAPI; installable as a PWA.
- **Letterboxd:** through the `lbd` CLI (already installed and signed in on the PC),
  invoked as a subprocess with JSON output. The app never reads or stores the Letterboxd
  cookie; `lbd` keeps it in `~/.letterboxd-cli/session.json`.
- **Streaming availability:** the JustWatch GraphQL API (unofficial, no key), not
  `lbd watch`. Decided 2026-12-16 after Checkpoint 2 showed Letterboxd's where-to-watch
  panel returns only 5 random services per call (the full list is a Letterboxd Pro
  feature). Accepted risk: the API is undocumented and may change.
- **TV:** Roku External Control Protocol (ECP), HTTP on port 8060.
- **Config:** one file holding TV IP (optional; SSDP discovery otherwise), server port,
  and nothing secret.
- **Access:** no login. Anyone on the home Wi-Fi can use the app, including posting
  Letterboxd entries. Accepted risk; a PIN can be added later.

### Backend modules (package `tvhub`)

| Module | Responsibility | Depends on |
|---|---|---|
| `roku` | ECP client: SSDP discovery, keypress, literal text input, launch, `query/apps`, `query/icon`, `query/active-app`, `query/media-player`, `query/device-info` | HTTP |
| `letterboxd` | `lbd` wrapper: search, film details (incl. TMDB id from the film page), watchlist/list import, live diary fetch, log/rate/review. Parses JSON into typed models; rejects unknown films; maps CLI failures to typed app errors | `lbd` subprocess |
| `justwatch` | Match a film to its JustWatch id (TMDB id first, else exact title + year), list playable offers (`FLATRATE`/`FREE`/`ADS`) with each service's own URL | HTTPS |
| `resolver` | Offers + subscribed services → ordered play plans; per-service rule table (pure) | — |
| `library` | Playlists, entries, ordering, imports, play sessions, diary mirror | DB |
| `api` | Thin FastAPI routes over the modules; serves the built PWA | all |

Modules interact only through their public functions; `api` holds no business logic.

## 3. Data model

| Table | Key fields | Notes |
|---|---|---|
| `film` | `id`, `letterboxd_slug` (unique), `title`, `year`, `poster_url`, `runtime`, `director`, `fetched_at` | Cache of `lbd` data; slug is the identity. |
| `playlist` | `id`, `name`, `description`, `source` (`local`/`letterboxd`), `source_url`, `imported_at`, `remove_when_watched` (bool, default false) | Imported playlists keep their source for re-import. |
| `playlist_entry` | `playlist_id`, `film_id`, `position`, `added_at`, `note` | Ordered; unique per (playlist, film). |
| `service` | `id` (e.g. `tubi`), `name`, `roku_channel_id`, `subscribed` (bool), `priority` | Seeded; user marks subscriptions and order. |
| `content_link` | `film_id`, `service_id`, `content_id`, `media_type`, `source` (`auto`/`manual`), `verified_at` | Unique per (film, service, source). |
| `play_session` | `id`, `film_id`, `service_id`, `plan` (`deep_link`/`search`/`open`), `status` (`playing`/`finished`/`unfinished`/`not_watched`), `started_at`, `ended_at`, `last_position_s`, `duration_s`, `diary_entry_id` (nullable) | One row per Play. |
| `diary_entry` | `id`, `film_id`, `watched_date`, `rating`, `liked`, `rewatch`, `review_text`, `tags`, `letterboxd_url` (unique when set), `origin` (`app`/`letterboxd`), `post_state` (`posted`/`pending`/`failed`), `synced_at` | Local diary mirror. |

Rules:

- **Import** (watchlist via `lbd watchlist`/`lbd live watchlist`, lists via `lbd films`
  on the list URL) is read-only toward Letterboxd. Re-importing a playlist adds new films
  and never duplicates or removes existing entries.
- Removing a film from a playlist never touches Letterboxd.
- The app never edits or deletes Letterboxd entries.

## 4. Play flow and resolver

```mermaid
sequenceDiagram
  participant U as User (PWA)
  participant API
  participant R as resolver
  participant J as JustWatch
  participant TV as Roku
  U->>API: Play film X
  API->>J: offers(justwatch id of X)
  J-->>API: playable offers with service URLs
  API->>R: plans(offers, stored links, subscribed services)
  R-->>API: ordered plans
  API-->>U: primary plan + alternatives
  U->>API: confirm
  API->>TV: POST /launch/{channel}?contentId=…&mediaType=…
  API->>TV: wait, then post-launch key (if the service has one)
  API->>API: create play_session (status playing)
  API-->>U: Remote screen with now playing
```

### Plan ordering

Only subscribed services are considered, in the user's priority order. Within that:

1. `manual` content link (from a pasted service URL).
2. `auto` link with `verified_at` set.
3. Fresh `auto` link from `lbd watch`.
4. Search fallback: launch the channel, enter its search, type the title with `Lit_`
   keypresses, using the service's recorded key sequence.
5. Open the channel only.

If no subscribed service carries the film, nothing is launched; the Film screen lists
where else it can be watched (from the same JustWatch data).

### Where IDs come from

The Letterboxd film page carries the TMDB id (`data-tmdb-id`). JustWatch search results
carry TMDB ids, so the film is matched exactly; the JustWatch id is stored on the film.
JustWatch `offers` return each service's own URL (`standardWebURL`) and package
`technicalName`. Observed (2026-12-16, country CA):

| Service | JustWatch technicalName | Target URL shape |
|---|---|---|
| Tubi | `tubitv` | `https://tubitv.com/movies/682992` |
| Prime Video | `amazonprimevideo`, `amazonprimevideowithads` | `https://app.primevideo.com/detail?gti=amzn1.dv.gti.<uuid>` |
| Crave (standalone) | `crave` | `https://www.crave.ca/en/movie/oppenheimer-61743` |
| Crave via Prime (not the user's) | `amazoncrave` | Prime GTI URL |
| Netflix | `netflix` | `https://www.netflix.com/title/81928701` |
| Pluto TV (2026-12-17) | `plutotv` (`plutotvfast` = live channels) | `https://pluto.tv/on-demand/movies/<slug>`; the Roku id is the 24-hex `contentId` on that page |
| Plex (2026-12-17) | `plex` (`plexfast` = live TV) | `https://watch.plex.tv/movie/<slug>?…&utm_content=<24-hex>`; Roku contentId `plex://movie/<24-hex>` |
| Fawesome (2026-12-17) | not in JustWatch CA | — |

### Per-service rule table (in code)

| Service | Roku channel | ID extraction | Launch | Post-launch key |
|---|---|---|---|---|
| Tubi | 41468 | `tubitv.com/movies/(\d+)` | `contentId={id}&mediaType=movie` | determined in M1 |
| Prime Video | 13 | GTI from `gti=`; ASIN if GTI is rejected by the Roku app | `contentId={id}&mediaType=movie` | `Select` (per roku-deeplink-spec) |
| Crave (standalone) | from `/query/apps` | ID from `crave.ca` URL, if the Roku app accepts it | `contentId={id}&mediaType=movie` | determined in M1 |
| Netflix | 12 | per roku-deeplink-spec | per spec | `Play` |
| YouTube | 837 | per roku-deeplink-spec | per spec | none |
| Apple TV | 551012 | none — app ignores deep links | open channel only | none |

Reference: <https://github.com/jacob-meacham/roku-deeplink-spec/blob/main/SPEC.md>.

### Facts established on the real TV in milestone 1

Each item has a defined outcome either way, so the design does not depend on the answer:

| Question | Outcome | Date |
|---|---|---|
| Tubi accepts the numeric ID as `contentId`? | Yes — deep link `41468?contentId=682992&mediaType=movie` reaches Tubi and plays with no keypress. Ads precede the film; `media-player` reports the ad's position/duration first, then the film's (6799 s for Charade). | 2026-12-16 |
| Prime accepts the GTI as `contentId`? | Yes — GTI deep link works: opens the Prime profile picker, then `Select` starts the film. The picker ignores keys for ~15–19 s after launch; an accepted press shows the player open after 4–8 s. Rule: settle 15 s, 3 attempts, 10 s polling. | 2026-12-16 |
| Crave Roku app accepts the crave.ca ID? | No — Crave (Roku 278425) ignores `contentId` (numeric `61743` and slug `oppenheimer-61743` both land on Crave home); open-channel only in M1. | 2026-12-16 |
| Tubi / Crave start playback after deep link without a keypress? | Tubi: yes, no post-launch key. Crave: no deep link, open-channel only. | 2026-12-16 |
| Search key sequence per service (Tubi, Prime, Crave) | Open — not yet tested. | — |
| Which services report `position`/`duration` in `query/media-player` | Tubi reports both; Prime reports position but no duration (finished-hint falls back to film runtime); Crave not exercised. | 2026-12-16 |
| `PowerOn` wakes the TV from standby over Wi-Fi | Open — not yet tested. | — |
| Does the Roku drop idle HTTP keep-alive connections? | Yes — idle connections are dropped; the client disables keep-alive (`max_keepalive_connections=0`). | 2026-12-16 |
| Does Letterboxd "where to watch" list the user's services? | No — returns 5 random services per call; offers come from the JustWatch GraphQL API. | 2026-12-16 |

### Launch verification

About 8 s after launch, read `query/active-app` and `query/media-player`. If the expected
channel is active and the player is playing or paused, set `verified_at` on the link used.
Otherwise the UI offers "Didn't start? Try search / Paste the link"; either choice
updates `content_link`. Every Play creates a `play_session`, whatever plan was used.

## 5. Sessions, unfinished films, log queue

- Session status: `playing` → `finished` | `unfinished` | `not_watched`.
- While a session is `playing`, the server polls `query/media-player` every 30 s and
  records `last_position_s`/`duration_s` (best effort). Polling stops when the active app
  changes or the TV is unreachable.
- **Log queue** = sessions with status `playing`.
- **Prompt on open:** for the newest queued session — "You started X (stopped at P of D)":
  - *Finished — log it*: opens the log form; on submit the session is `finished`, linked to
    the diary entry, and the film is removed from playlists with `remove_when_watched`.
  - *Didn't finish — keep it*: `unfinished`; the film appears in **Continue watching** and
    stays in its playlists. Playing again starts a new session; the service handles resume.
  - *Didn't really watch it*: `not_watched`; no other effect.
  - If `last_position_s ≥ 0.9 × duration_s`, *Finished* is preselected. Never auto-logged.
- **Continue watching** = films whose latest session is `unfinished`.
- Finishing a film that has earlier `unfinished` sessions closes all of them and creates
  exactly one diary entry.

## 6. Letterboxd diary mirror

- **Log from the app:** post with `lbd log`/`lbd diary` (rating, review, like, tags,
  date). Write the local `diary_entry` first with `post_state = pending`, then set
  `posted` (and `letterboxd_url` when known) on success. Pending entries are retried at
  startup and on manual sync.
- **Pull:** "Sync diary" (also at startup) fetches `lbd live diary` and upserts by
  `letterboxd_url`, `origin = letterboxd`.
- **Conflicts:** Letterboxd wins for entries that exist there.
- Add-only: no edit or delete of existing Letterboxd entries from the app.

## 7. Remote and now playing

- **Remote:** D-pad + OK, Back, Home, Info, Rev/Play-Pause/Fwd, Instant Replay, Volume ±,
  Mute, Power; app launcher grid from `query/apps` with icons (subscribed services first);
  keyboard field sending `Lit_` characters, Backspace, Enter. On desktop, arrow keys,
  Enter, Backspace and Space map to remote keys while the Remote screen is focused.
- **Now playing:** active app name/icon; player state, position/duration and progress bar
  when reported; film title and poster only when the playback belongs to a tvhub session.
  Full panel on the Remote screen, mini bar elsewhere. Polled every 2 s while a screen is
  open.
- **TV status indicator:** connected / unreachable / control disabled (HTTP 403 →
  instructions to enable *Control by mobile apps* in Advanced system settings).

## 8. Screens

| Screen | Contents |
|---|---|
| Home / Playlists | Prompt banner, Continue watching row, playlists, Import from Letterboxd |
| Playlist | Ordered films, drag to reorder, add film (search via `lbd q`), `remove_when_watched` toggle |
| Film | Poster, year, runtime, director; where to watch (subscribed highlighted); Play + alternatives; Log; add to playlist; paste service link |
| Remote | Section 7 |
| Diary | Mirror, newest first; pending/failed entries flagged; Sync |
| Settings | TV IP / discovery, services (subscribed, order), Letterboxd session status (`lbd whoami`) |

## 9. Error handling

The `roku` and `letterboxd` modules convert every external failure into a small set of
typed errors; the API maps them to HTTP status codes; the UI shows a specific message.
No silent swallowing, no partial DB writes on failure.

| Failure | Detection | Behavior |
|---|---|---|
| TV unreachable | ECP timeout (2 s) | Red status; rediscover (SSDP); Play disabled |
| Control by mobile apps off | ECP 403 | Banner with the setting path |
| Deep link failed | Launch verification | "Didn't start?" options; link not verified |
| `lbd` session expired | `lbd` auth error | Banner with `lbd login --cookie` steps; writes stay `pending` |
| Letterboxd down / rate-limited | `lbd` non-zero exit | Reads use cached film data; writes `pending`, retried |
| `lbd` output changed | JSON/model validation error | Error names command and field; nothing written |
| `lbd` missing | Startup `lbd version` check | Server runs; Letterboxd features disabled with message |

## 10. Testing

- **Unit (pytest):** per-service URL → ID rules; plan ordering; session state transitions;
  import de-duplication; diary upsert by URL; pending-retry logic.
- **Contract:** recorded `lbd` JSON outputs as fixtures, parsed into the typed models.
- **Fake ECP server:** in-process HTTP fake with configurable active app and media state;
  used by API tests for launch, verification, polling and error mapping.
- **Real device:** a milestone is done only after it works on the Sharp TV. Milestone 1
  ends with a film launched from the phone, playing on the TV, and logged to Letterboxd.
- **Frontend:** type-check and build; verified by use in phone and desktop browsers.

## 11. Delivery order

Milestone 1 is a thin working slice, kept as production code: pick a film → Play on a
subscribed service via deep link → play session created → log to Letterboxd and the local
diary. It includes establishing the real-TV facts in section 4. Later milestones add
playlists and import, search fallback and manual links, the full remote and now playing,
continue watching, and diary sync.
