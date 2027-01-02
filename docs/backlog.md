# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2027-01-01.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Top priority** (ICE review 2027-01-01) ||||
| #319 Bug: red error after starting a film on the TV | Shows on every launch from the phone; a few lines on the server, no app release | S | — |
| #307 Bug: logging a film again duplicates its diary entry or erases its review | Reviews can be lost today, and the loss reaches Letterboxd; ships before #302 | S | — |
| #321 Fail closed when no API token is configured | A missing token serves `/api/*` unauthenticated; a security gap, so it goes before new features | S | — |
| #306 Check which source could replace JustWatch | JustWatch is unofficial and could block tvhub; the check may also give #300 and #303 reliable dates | S | — |
| #224 Close the play session as unfinished when the TV stops playing | Stopped films never reach Continue watching unless closed by hand; found testing #207 | M | — |
| #301 Surprise me: pick a film from my Watchlist | Smallest of the group, no dependencies, useful every session | S | — |
| #303 Availability alerts | A Watchlist film reaching my services goes unnoticed; needs push from the server and a scheduled check | L | #306 |
| #308 Edit and delete a diary entry on the phone | Only the PC command line can correct the Diary | M | #307 |
| #331 Help me turn review notes into a short review with DeepSeek | Formats review notes into a short French review in my voice; pairs with diary editing (#308) | M | — |
| #300 New on my services | Browse what just arrived on my services; starts with a JustWatch data check that can stop it early | M | #306 |
| **Core library features** ||||
| #304 Fill the Sandbox with a copy of the Live database | PC tests run on an empty library today, so Recommended and playlists can't be tested safely; found testing #232 | M | — |
| **TV control** ||||
| #309 "I gave up on it" | The phone has no way to say I disliked a film I stopped, so recommendations miss it; shares its menu with #318 | S | — |
| #318 Continue watching: log or dismiss a film from Home | Resume is the only button, so finished or unwanted films stay in the list; shares its menu with #309 | S | #307 |
| #311 Credits hint and "rate it" reminder when a film ends | I miss scenes after the credits and forget to log; the reminder uses #224's rule for when a film has stopped, the hint can ship before it | M | #224 (reminder) |
| #313 Type the title into Crave and other open-only apps | Crave, Apple TV, TV5+ and Télé-Québec can't open a film directly; starts with a 10-minute TV test that can stop it | S | TV test |
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| **Discovery and diary** ||||
| #314 Does it fit my evening | Length decides late in the evening and the Watchlist doesn't show it; also gives Surprise me a length to respect | S/M | #301 |
| #302 Your year in film, counting every rewatch | No look back at the year today; the Diary must first keep each viewing instead of moving the date | M | — |
| #310 Tap a director or actor to see their films | Names are plain text, and I often choose by director; #306's result may make checking services cheaper | M | — |
| #312 Seen sessions on the phone | Only possible on the PC through an AI assistant; needs #302's rule for films seen long ago | M | #302 |
| **Music** ||||
| #132 Open a YouTube Music playlist on the TV | Play my music without the remote; needs playlist source + playlist deep-link check | M | — |
| #133 Now Playing shows music casting from my phone | Notification listener; the phone is the only source of "what's playing" | M | — |
| **Reliability and architecture** (review 2027-01-01; data risk first) ||||
| #327 Enable foreign keys on every libsql connection | On Cloud Run only the first connection per process enforces them, so dangling rows are written silently; one-line fix | S | — |
| #326 Commit idempotent results with their side effect; keys for all retried writes | A killed instance can replay a logged film; playlists, feedback and diary edits have no key at all | M | — |
| #320 Fence schema version; atomic one-step upgrade across CLI, service and Job | Three binaries upgrade the same Turso database unlocked, and older code runs on a newer schema | M | #327 (same `init_schema` code) |
| #323 Stop syncing a fresh Turso replica per DB block; bound replica size | Full sync on 60+ `with` blocks and a replica in in-memory `/tmp` against the 1 GiB limit | M | — |
| #322 Read-only GET /api/recommendations; resumable CPU-backed refills | GET writes and starts daemon threads Cloud Run throttles (ADR 0006, 0008); the last `KNOWN_WRITERS` entry | M | #254, #255 |
| #325 Split RecommendationEngine; remove thread-shared mutable state | Refill threads write fields request threads read; 1711-line module | M | #254 |
| #324 Split rule-holding code out of Hub and library.py by concept | 1263-line Hub across 12+ concepts, with a drifted `_normalize_title` copy | L | — |
| #328 Slim the Cloud Run serving image | Cost and cold start: offline reco deps and LightGBM load on every API start | S/M | — |
| #329 DB-aware health, structured logs, no upstream error text to clients | Outages go unseen and raw upstream errors reach the app; low severity | M | — |
| **Architecture: deepen shallow modules** (reviews 2026-12-28, passes 1 and 2) ||||
| #254 One recommendation refill run for normal and mood sources | Two copies share mutable engine state; 6 recent reco fixes landed here; absorbs #267 | M | — |
| #255 One module for the Recommended feed lifecycle | GET mutates, spawns threads and recurses; home of #240-type bugs; absorbs #268 | M | #254 |
| #256 Film resolution and availability in one module | `recommend.py` is a library for `similar`/`backfill`; absorbs #227–#229; Similar badges lack the VF/TOU.TV of `Hub._service_names` | M | — |
| #264 One frontend playback path to the TV | Three plan-choice paths, copied close/log; client half of #207 | S | — |
| #257 One taste history and scorer for build and serving | Build and serving disagree on Want films and scores; artifact SQL in 4 sites | M | — |
| #258 Mood plan lives in reco/mood.py | Mood rules split across 3 modules | M | #254 |
| #215 TV status module exposes label, down state and wake | Down rule, labels and wake logic copied into two screens | S | — |
| #266 TV setup state out of Settings.svelte | 450-line untested component; probes race; after #215's status value | M | — |
| #260 One playlist module; resolve remove_when_watched | `remove_when_watched` is a dead option | S | — |
| #261 Exclusions as named policies | Flag switchboard; "If you liked" drops title exclusions | S | — |
| #265 YouTube search onto the paged list | Private pager without stale-response guard | S | — |
| #249 Live database spells `play_session.PLAN`, `tmdb_miss.KEY` | Broke production after #244; #248 made lookups case-insensitive, so it's schema hygiene now | S | — |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code; deploy still uses `--cpu-throttling` | M | — |
| **Later** ||||
| #91 Share to tvhub | Low priority; the add-to-playlist sheet it needs exists | M | — |
| #75 TV series alongside films | A whole new content type | XL | — |
| #22 Share a review to the Facebook group | Low priority; Meta removed the API, so it can only build text to paste | S/M | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
