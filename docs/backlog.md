# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-24.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Next: Recommendation engine v3** (epic #187) ||||
| #190 Retrieval from neighbours | Fixes freshness / dry pool | M | — |
| #192 Learned ranker | Hit rate, the top goal | L | — |
| #193 Diversity and quotas | Discovery | S | #192 |
| #194 Mood prompt | Steerable feed | L | #190, #192 |
| #195 Feedback labels and v2 cleanup | Keeps learning; removes dead code | S | #192 |
| **Architecture: deepen shallow modules** (review 2026-12-28) ||||
| #205 One entry point that builds a configured tvhub | Ends the four database-target rules; gives #181's fix a home and every later refactor one test fixture | M | — |
| #206 One module records a watch | Four call sites log a watch with different side writes; the playlist-removal rule is hidden in SQL | M | #205 |
| #207 One way to start playback on the TV | Callers chain five Hub methods; the CLI already got the remote branch wrong (#201) | M | — |
| #208 Give Letterboxd sync one owner | Sync state machine is 18 SQL fragments; HTTP and CLI apply different gates | L | — |
| #209 Film identity in one module | Find-or-create copied; each external id attached from a different file | M | — |
| #210 Typed API response shapes shared with the frontend | Responses are raw rows retyped by hand in `api.ts`; drift already filed in #116 | M | — |
| #211 Move screen navigation out of App.svelte | Hottest frontend file, untested; owns the tab-depth rule and the openFilm race | M | — |
| **Letterboxd sync correctness** ||||
| #181 `tvhub --db local` writes into the Turso replica file | Data safety: any `--db local` write can corrupt the prod replica on this machine; small config/CLI fix | S | — |
| #175 Clearing a rating or review in tvhub leaves the old one on Letterboxd | Same edit sync as #138; one API probe for how to clear a field, then a `_patch_body` fix. #162's `--clear-review` needs it | S | — |
| #204 HTTP Letterboxd sync result drops the updated and deleted counts | The app can't report edits or deletions that reached Letterboxd | S | — |
| **Quick UX wins** ||||
| #201 `tvhub play` presses post-launch keys in remote mode without launching anything | Wrong keys sent to the TV; minimal guard, the structural version is #207 | S | — |
| #202 404 errors show the raw `not_found` code in the app | One missing message plus a backend/frontend code-parity test | S | — |
| #203 CLI prints a traceback for four expected errors | Four types missing from `EXPECTED_ERRORS` | S | — |
| #52 Undo after adding to or removing from a playlist or the Diary | All that's left of #52: add-to-playlist on every card and New playlist already shipped | S | — |
| #102 Seen sessions cleanups | Small, nothing blocking | S | — |
| **Core library features** ||||
| #154 Open a film on the phone when no Roku is reachable | New capability: watch away from home; spike + PRD done | M | — |
| #89 One search for TMDB and TOU.TV | TOU.TV now shares the Apps tab (with YouTube); its dependencies are closed | L | — |
| #169 Drag to reorder films in a playlist | Follow-up to #3: replace Move up/down with a touch drag UI; the position-based move endpoint already ships | S | — |
| #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **TV control** ||||
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| **Music** ||||
| #132 Open a YouTube Music playlist on the TV | Play my music without the remote; needs playlist source + playlist deep-link check | M | — |
| #133 Now Playing shows music casting from my phone | Notification listener; the phone is the only source of "what's playing" | M | — |
| **Later** ||||
| #161 Discover installed Roku apps and offer them as services | `/query/apps` already lists every installed app; today tvhub ignores anything not in `RULES`. Also makes subscription per-device, replacing the one global `subscribed` set | L | — |
| #184 Tap a rent/buy offer to rent or buy the film | Follow-up to #44's rent/buy list; JustWatch already sends each store's page for the film. Where it opens (TV store app or phone) is open | S/M | — |
| #91 Share to tvhub | Low priority; the add-to-playlist sheet it needs exists | M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |
| #22 Share a review to the Facebook group | Low priority; Meta removed the API, so it can only build text to paste | S/M | — |
| **Refactor & cleanup** ||||
| #116 Dedup & consistency cleanup (title norm, db.session, Roku ordering, type drift, filmByTmdb, hygiene) | Low-risk one-source-of-truth fixes that stop frontend/backend drift | S | — |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code | M | — |
| #212 One frontend module for film search and lookup | Search state and `api.film` hints copied across four screens | S | — |
| #213 One catalogue of errors for HTTP, CLI and app | Three hand-kept tables, already drifted (#202, #203) | S | — |
| #214 Cached streaming offers own their expiry and encoding | `film_offer` leaks JSON and TTL into `core.py`; mirror `tmdb_meta` | S | — |
| #215 TV status module exposes label, down state and wake | Down rule, labels and wake logic copied into two screens | S | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
