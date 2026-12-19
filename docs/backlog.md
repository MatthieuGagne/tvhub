# Backlog priority

Ordered list of open GitHub issues; work top-down. GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-19.

| # | Issue | Why at this rank | Size | Needs |
|---|---|---|---|---|
| **Now: bugs and quick fixes** |||||
| 1 | #63 Recommended stuck on "Building…" | The feature stays unusable until the database row is fixed by hand | S | — |
| 2 | #79 Back and swipe-back follow app history | Worst usability bug; the other navigation work builds on it | M | — |
| 3 | #70 Bump `action-gh-release` to v3 | 5-minute change that silences the Node 20 warning on every release | S | — |
| 4 | #65 App version from the release tag | Small, and #76 needs it | S | — |
| 5 | #76 In-app update check | Every UX release below then reaches the phone in one tap | M | #65 |
| **Next: navigation** |||||
| 6 | #81 Fixed bottom navigation bar | The biggest improvement to looks and ease of use | M | — |
| 7 | #80 Film keeps a link back to where it came from | Fixes the "where was I?" problem | M | #79 |
| 8 | #83 Settings screen; Close or Cancel on sheets and forms | Removes the dead ends | S/M | — |
| 9 | #82 Now Playing bar and one TV status | The contradicting status is a bug; the bar goes with the bottom nav | M | #81 |
| 10 | #29 Continue watching and the log prompt | Gives the new Home tab its content | M | #81 |
| 11 | #71 Wake the TV from standby | Turning the TV on happens every day; the method was already tested on the real TV | M | — |
| **Then: quick UX wins** |||||
| 12 | #86 Labels, empty screens, search box | Cheap | S | — |
| 13 | #85 TOU.TV wording, posters, "Playing on TV" state | Cheap; includes a visible bug | S | — |
| 14 | #87 Loading feedback | Cheap; pairs with #63 | S | — |
| 15 | #39 Same service order everywhere | Small consistency fix | S | — |
| 16 | #88 Pull-to-refresh and long-press | Reuses #83's bottom sheets | S | #83 |
| 17 | #33 TV error banners and offline banner | Closes the remaining error cases | S/M | — |
| **Core library features** |||||
| 18 | #52 Add to playlist from any card, with Undo | Most frequent library action | M | #83 |
| 19 | #3 Manage playlists | Backend for #84's menu | M | — |
| 20 | #84 Playlist header, search, Diary grouping | 114-film playlists can't be searched | M | #3 |
| 21 | #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| 22 | #47 TOU.TV availability via TMDB | Better data before search is merged | S/M | — |
| 23 | #89 One search for TMDB and TOU.TV | Removes the TOU.TV tab | L | #81, #47 |
| 24 | #4 Choose services in Settings | Removes the two `services` lists in the config files | M | — |
| 25 | #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **Later** |||||
| 26 | #73 Remembered devices across networks | Only matters at the chalet | M | #71 |
| 27 | #74 YouTube search from the phone | Research first | M | — |
| 28 | #12 Crave search fallback | The `Lit_` key approach is fragile | M | — |
| 29 | #44 VF badge and rental fallback | Nice to have | M | — |
| 30 | #32 Letterboxd sync status on the PC | PC only | M | — |
| 31 | #91 Share to tvhub | Low priority | M | #52 |
| 32 | #22 Share a review to the Facebook group | Low priority | S/M | — |
| 33 | #75 TV series alongside films | A whole new content type | XL | #89 |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
