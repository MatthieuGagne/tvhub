# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-24.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Next: Letterboxd sync correctness** ||||
| #143 Edits and deletions in the diary never reach Letterboxd | Letterboxd is going wrong now (duplicate Backrooms and Inland Empire entries); one `lbd` edit/delete spike covers both | M | — |
| #138 Rewatch updates the existing diary entry | Same problem from the rewatch side; reuses #143's edit mechanism | M | #143 |
| #32 Letterboxd sync status on the PC | Shows the next sync failure instead of hiding it | M | — |
| **Quick UX wins** ||||
| #88 Pull-to-refresh and long-press | Reuses #83's bottom sheets | S | — |
| #52 Undo after adding to or removing from a playlist or the Diary | All that's left of #52: add-to-playlist on every card and New playlist already shipped | S | — |
| #102 Seen sessions cleanups | Small, nothing blocking | S | — |
| **Core library features** ||||
| #154 Open a film on the phone when no Roku is reachable | New capability: watch away from home; spike + PRD done | M | — |
| #84 Playlist search/sort, pinned header, Diary by month | The merged Watchlist (114+ films) still can't be searched | M | — |
| #89 One search for TMDB and TOU.TV | TOU.TV now shares the Apps tab (with YouTube); its dependencies are closed | L | — |
| #162 CLI as a full DB management surface (diary, reviews, playlists, seen) with local + prod targets | Tooling: everything the phone does, from the terminal | M | #143 |
| #169 Drag to reorder films in a playlist | Follow-up to #3: replace Move up/down with a touch drag UI; the position-based move endpoint already ships | S | — |
| #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **TV control** ||||
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| #171 Phone media controls for what's playing on the TV | Pause/skip and see time left from the lock screen, no app open; native MediaSession + foreground service polling the Roku | M | — |
| **Music** ||||
| #132 Open a YouTube Music playlist on the TV | Play my music without the remote; needs playlist source + playlist deep-link check | M | — |
| #133 Now Playing shows music casting from my phone | Notification listener; the phone is the only source of "what's playing" | M | — |
| **Later** ||||
| #161 Discover installed Roku apps and offer them as services | `/query/apps` already lists every installed app; today tvhub ignores anything not in `RULES`. Also makes subscription per-device, replacing the one global `subscribed` set | L | — |
| #44 VF badge and rental fallback | Nice to have | M | — |
| #91 Share to tvhub | Low priority; the add-to-playlist sheet it needs exists | M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |
| #22 Share a review to the Facebook group | Low priority; Meta removed the API, so it can only build text to paste | S/M | — |
| **Refactor & cleanup** ||||
| #116 Dedup & consistency cleanup (title norm, db.session, Roku ordering, type drift, filmByTmdb, hygiene) | Low-risk one-source-of-truth fixes that stop frontend/backend drift | S | — |
| #118 Operational risks (Cloud Run cpu-throttling, Roku key parity) | Decisions/parity tests, not urgent code | M | — |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
