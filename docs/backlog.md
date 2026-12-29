# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-24.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Next: Recommendation engine v3** (epic #187) ||||
| #195 Feedback labels and v2 cleanup | Keeps learning; removes dead code | S | #192 |
| **Mood prompt follow-ups** (simplify review of #194) ||||
| #239 Mood filters reject valid multi-genre / country moods | Real moods end in "nothing available" | S | — |
| #240 Recommended screen doesn't show the mood set when it finishes | Must leave and return to see the set | S | — |
| #234 Mood anchors resolve to the first TMDB search hit | Wrong anchor skews the whole mood | S | — |
| #235 Mood refill makes its TMDB requests one at a time | Mood set wait time | S | — |
| #236 Mood-fit re-embeds every candidate on each mood refill | Refill CPU and delay | S–M | — |
| **Architecture: deepen shallow modules** (review 2026-12-28) ||||
| #210 Typed API response shapes shared with the frontend | Responses are raw rows retyped by hand in `api.ts`; drift already filed in #116 | M | — |
| #211 Move screen navigation out of App.svelte | Hottest frontend file, untested; owns the tab-depth rule and the openFilm race | M | — |
| #227 Attach JustWatch hint on existing TMDB row | Deferred minor from #209; decide whether resolve_tmdb should attach a missing hint | S | — |
| #228 Backfill self-conflict fallback | Deferred minor from #209; owner_id None path reports a film against itself | S | — |
| #229 Narrow resolve_tmdb title before find_or_create | Deferred minor from #209; runtime-safe str \| None type mismatch | S | — |
| **Letterboxd sync correctness** ||||
| #175 Clearing a rating or review in tvhub leaves the old one on Letterboxd | Same edit sync as #138; one API probe for how to clear a field, then a `_patch_body` fix. #162's `--clear-review` needs it | S | — |
| **Quick UX wins** ||||
| #202 404 errors show the raw `not_found` code in the app | One missing message plus a backend/frontend code-parity test | S | — |
| #203 CLI prints a traceback for four expected errors | Four types missing from `EXPECTED_ERRORS` | S | — |
| #233 `diary edit` prints `dirty` after it already synced | Stale CLI output: `edit_diary` reads the row before the inline sync; `log` already re-reads | S | — |
| #237 Speed up the backend test suite: xdist and a shared TLS context | Suite takes 146 s; profiled fix brings it to about 36 s, and the TLS change also speeds app startup | S | — |
| #52 Undo after adding to or removing from a playlist or the Diary | All that's left of #52: add-to-playlist on every card and New playlist already shipped | S | — |
| #102 Seen sessions cleanups | Small, nothing blocking | S | — |
| **Core library features** ||||
| #232 PC app works out of the box: token from `.env`, Roku control | The local web UI needs a manual token paste and can't reach the TV; blocks testing Letterboxd sync from the PC | M | — |
| #154 Open a film on the phone when no Roku is reachable | New capability: watch away from home; spike + PRD done | M | — |
| #89 One search for TMDB and TOU.TV | TOU.TV now shares the Apps tab (with YouTube); its dependencies are closed | L | — |
| #169 Drag to reorder films in a playlist | Follow-up to #3: replace Move up/down with a touch drag UI; the position-based move endpoint already ships | S | — |
| #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **TV control** ||||
| #224 Close the play session as unfinished when the TV stops playing | Stopped films never reach Continue watching unless closed by hand; found testing #207 | M | — |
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
