# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-28.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Dev safety** ||||
| #246 Tests can load and print the real API token from .env | Leaked the token in test output twice; `conftest.py` clears env vars but `config` still falls back to the repo's `.env` | S | — |
| **Mood prompt follow-ups** (simplify review of #194) ||||
| #239 Mood filters reject valid multi-genre / country moods | Real moods end in "nothing available" | S | — |
| #240 Recommended screen doesn't show the mood set when it finishes | Must leave and return to see the set | S | — |
| #234 Mood anchors resolve to the first TMDB search hit | Wrong anchor skews the whole mood | S | — |
| **Live defects** ||||
| #259 Play sessions own the one-open-session rule | Two films can be "playing" at once; closing one resurrects the other. #224 adds a transition here | S | — |
| #270 `api.ts` timeout rejects but never aborts the fetch | A retried POST can duplicate a request still being processed | S | — |
| #271 `api.recommendationFeedback` fabricates missing response fields | Masks drift the generated types would catch | S | — |
| **Quick UX wins** ||||
| #202 404 errors show the raw `not_found` code in the app | One missing message plus a backend/frontend code-parity test | S | — |
| #203 CLI prints a traceback for four expected errors | Four types missing from `EXPECTED_ERRORS` | S | — |
| #233 `diary edit` prints `dirty` after it already synced | Stale CLI output: `edit_diary` reads the row before the inline sync; `log` already re-reads | S | — |
| #102 Seen sessions cleanups | Small, nothing blocking | S | — |
| #272 Card says "On your Want list" instead of Watchlist | One label and two test assertions; matches the glossary | S | — |
| **Core library features** ||||
| #232 PC app works out of the box: token from `.env`, Roku control | The local web UI needs a manual token paste and can't reach the TV; blocks testing Letterboxd sync from the PC | M | — |
| #154 Open a film on the phone when no Roku is reachable | New capability: watch away from home; spike + PRD done | M | — |
| #89 One search for TMDB and TOU.TV | TOU.TV now shares the Apps tab (with YouTube); one search form component comes first | L | #252 |
| #169 Drag to reorder films in a playlist | Follow-up to #3: replace Move up/down with a touch drag UI; the position-based move endpoint already ships | S | — |
| #64 Availability on playlist cards | The `film_offer` cache exists; left: typed fresh reads and a background refresh | M | #214 |
| **TV control** ||||
| #224 Close the play session as unfinished when the TV stops playing | Stopped films never reach Continue watching unless closed by hand; found testing #207 | M | #259 |
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| **Music** ||||
| #132 Open a YouTube Music playlist on the TV | Play my music without the remote; needs playlist source + playlist deep-link check | M | — |
| #133 Now Playing shows music casting from my phone | Notification listener; the phone is the only source of "what's playing" | M | — |
| **Architecture: deepen shallow modules** (reviews 2026-12-28, passes 1 and 2) ||||
| #213 One catalogue of errors for HTTP, CLI and app | In progress on branch `213-error-catalogue`; three hand-kept tables already drifted (#202, #203) | S | — |
| #254 One recommendation refill run for normal and mood sources | Two copies share mutable engine state; 6 recent reco fixes landed here; absorbs #267 | M | — |
| #255 One module for the Recommended feed lifecycle | GET mutates, spawns threads and recurses; home of #240-type bugs; absorbs #268 | M | #254 |
| #263 Recommended screen controller as a headless module | Polling survives tab change and rewrites cleared cache; no test today | S | — |
| #214 Cached streaming offers own their expiry and encoding | `film_offer` leaks JSON and TTL into `core.py`; mirror `tmdb_meta`. Base for #256 and #64 | S | — |
| #256 Film resolution and availability in one module | `recommend.py` is a library for `similar`/`backfill`; title rule 3× + skipped once (#234); absorbs #227–#229 | M | #214 |
| #264 One frontend playback path to the TV | Three plan-choice paths, copied close/log; client half of #207 | S | — |
| #257 One taste history and scorer for build and serving | Build and serving disagree on Want films and scores; artifact SQL in 4 sites | M | — |
| #258 Mood plan lives in reco/mood.py | Mood rules split across 3 modules; #239 fixed in one place | M | #254 |
| #215 TV status module exposes label, down state and wake | Down rule, labels and wake logic copied into two screens | S | — |
| #266 TV setup state out of Settings.svelte | 450-line untested component; probes race; after #215's status value | M | — |
| #260 One playlist module; resolve remove_when_watched | `remove_when_watched` is a dead option | S | — |
| #261 Exclusions as named policies | Flag switchboard; "If you liked" drops title exclusions | S | — |
| #262 One diary-entry to log-request conversion | Two converters disagree on tags; editable fields split 5 ways | S | — |
| #252 One search-form component for Lookup and Now Playing | Search form markup still duplicated in two screens after #212 | S | — |
| #265 YouTube search onto the paged list | Private pager without stale-response guard | S | — |
| #249 Live database spells `play_session.PLAN`, `tmdb_miss.KEY` | Broke production after #244; #248 made lookups case-insensitive, so it's schema hygiene now | S | — |
| #251 CLI follow-ups from #244: `recommend` output untested, `openapi` ignores `--sandbox` | Deferred minors; harmless | S | — |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code; deploy still uses `--cpu-throttling` | M | — |
| **Later** ||||
| #161 Discover installed Roku apps and offer them as services | `/query/apps` already lists every installed app; today tvhub ignores anything not in `RULES`. Also makes subscription per-device, replacing the one global `subscribed` set | L | — |
| #184 Tap a rent/buy offer to rent or buy the film | Follow-up to #44's rent/buy list; JustWatch already sends each store's page for the film. Where it opens (TV store app or phone) is open | S/M | — |
| #91 Share to tvhub | Low priority; the add-to-playlist sheet it needs exists | M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |
| #22 Share a review to the Facebook group | Low priority; Meta removed the API, so it can only build text to paste | S/M | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
