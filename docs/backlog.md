# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-20.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **First: before Christmas away (another house's Roku)** ||||
| #73 Remembered devices across networks | The phone only knows the TV on the current network; pick or remember another house's Roku | M | — |
| #122 Store device/network info in the backend DB | Make the #73 device store durable: survive reinstall, share across devices | M | #73 |
| #4 App inventory and service settings | Another Roku has different apps; choose services from the phone instead of the config files | M | — |
| #33 TV error banners and offline banner | Clear errors when a new TV refuses control or is unreachable | S/M | — |
| **Next: recommendations** ||||
| #94 Recommendation engine v2 (all slices done; close after a few real batches) | Core feature: less obvious picks, a new/old mix, feedback that teaches | L | — |
| #120 "Not my genre" penalty too broad on mixed-genre films | One answer on a horror-action film pushes down horror, a genre I love | S | — |
| #115 Squash DB migrations + remove dead code (python-multipart, no-op try/except, batch_size, pool_score/llm_confidence) | Do right after slice 3 lands: squash v1–v5 into one baseline and make `SCHEMA_VERSION` the real gate before slice 4 or #117 adds another migration. Turso is golden, so the old chain is dead | S | — |
| **Then: quick UX wins** ||||
| #86 Labels, empty screens, search box | Cheap | S | — |
| #87 Loading feedback | Cheap; blank areas and dimmed buttons look broken | S | — |
| #39 Same service order everywhere | Small consistency fix | S | — |
| #88 Pull-to-refresh and long-press | Reuses #83's bottom sheets | S | — |
| **Core library features** ||||
| #47 TOU.TV films work like other services (TMDB link) | Better data before search is merged | S/M | — |
| #107 Load long lists and search in pages | Search stops at 10 results; #89 and #84 should be built on paged results | M | — |
| #89 One search for TMDB and TOU.TV | Removes the TOU.TV tab | L | #47, #107 |
| #102 Seen sessions cleanups | Touches the seen-session code #110 just changed | S | — |
| #32 Letterboxd sync status on the PC | Watchlist now syncs to Letterboxd; failed syncs must be visible | M | — |
| #52 Add to playlist from any card, with Undo | Most frequent library action | M | — |
| #3 Manage playlists | Backend for #84's menu | M | — |
| #84 Playlist header, search, Diary grouping | The merged Watchlist (114+ films) can't be searched | M | #3 |
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **Later** ||||
| #74 YouTube search from the phone | Researched: Data API search + video deep link | M | — |
| #12 Crave search fallback | The `Lit_` key approach is fragile | M | — |
| #44 VF badge and rental fallback | Nice to have | M | — |
| #91 Share to tvhub | Low priority | M | #52 |
| #22 Share a review to the Facebook group | Low priority | S/M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |
| **Refactor & cleanup** ||||
| #116 Dedup & consistency cleanup (title norm, db.session, Roku ordering, type drift, filmByTmdb, hygiene) | Low-risk one-source-of-truth fixes that stop frontend/backend drift | S | — |
| #117 Structural refactors (split Hub, cache TMDB posters, unify exclusion query, config taste) | Shrinks the god-modules and cuts redundant TMDB calls per refresh; its poster column must follow #94 slice 3's v5 | M | #115 |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code | M | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
