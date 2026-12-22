# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-21.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Next: recommendations** ||||
| #120 "Not my genre" penalty too broad on mixed-genre films | One answer on a horror-action film pushes down horror, a genre I love | S | — |
| **Then: quick UX wins** ||||
| #131 Match a film: relink a wrong match, keep the search field above the keyboard | Follow-up to #86; relink needs a link_source flag + migration, keyboard bug is frontend-only | S/M | — |
| #87 Loading feedback | Cheap; blank areas and dimmed buttons look broken | S | — |
| #39 Same service order everywhere | Small consistency fix | S | — |
| #88 Pull-to-refresh and long-press | Reuses #83's bottom sheets | S | — |
| #130 Now Playing shows my rating, seen status, Watchlist state | Library context on the screen used most while watching | S/M | — |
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
| **Music & YouTube on the TV** ||||
| #74 YouTube search from the phone | Researched: Data API search + video deep link | M | — |
| #132 Open a YouTube Music playlist on the TV | Play my music without the remote; needs playlist source + playlist deep-link check | M | #74 |
| #133 Now Playing shows music casting from my phone | Notification listener; the phone is the only source of "what's playing" | M | — |
| #12 Crave search fallback | The `Lit_` key approach is fragile | M | — |
| #44 VF badge and rental fallback | Nice to have | M | — |
| #91 Share to tvhub | Low priority | M | #52 |
| #22 Share a review to the Facebook group | Low priority | S/M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |
| **Refactor & cleanup** ||||
| #116 Dedup & consistency cleanup (title norm, db.session, Roku ordering, type drift, filmByTmdb, hygiene) | Low-risk one-source-of-truth fixes that stop frontend/backend drift | S | — |
| #117 Structural refactors (split Hub, cache TMDB posters, unify exclusion query, config taste) | Shrinks the god-modules and cuts redundant TMDB calls per refresh; its poster column must follow #94 slice 3's v5 | M | — |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code | M | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
