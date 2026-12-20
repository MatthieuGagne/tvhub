# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-19.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Now: bugs and quick fixes** ||||
| #99 Search box behind the top bar; tab bar on the keyboard | Hurts every search since #81 | S | — |
| #100 Saved app token kept out of the Settings input | The token leaks through the accessibility tree | S | — |
| #103 Letterboxd sync doesn't store the Letterboxd entry ID | Every synced entry loses its link; the backlog to fix grows with each sync | S | — |
| **Next: recommendations** ||||
| #94 Recommendation engine v2 | Core feature: less obvious picks, a new/old mix, feedback that teaches | L | — |
| **Next: navigation** ||||
| #83 Settings screen; Close or Cancel on sheets and forms | Removes the dead ends | S/M | — |
| #82 Now Playing bar and one TV status | The contradicting status is a bug; the bar goes with the bottom nav | M | — |
| #29 Continue watching and the log prompt | Gives the new Home tab its content | M | — |
| #71 Wake the TV from standby | Shipped in PR #104 (0.6.1); only the Wake-on-LAN path is still untested (the TV must be off long enough to stop answering ECP) | S | — |
| **Then: quick UX wins** ||||
| #86 Labels, empty screens, search box | Cheap | S | — |
| #85 TOU.TV wording, posters, "Playing on TV" state | Cheap; includes a visible bug | S | — |
| #87 Loading feedback | Cheap; pairs with #63 | S | — |
| #39 Same service order everywhere | Small consistency fix | S | — |
| #88 Pull-to-refresh and long-press | Reuses #83's bottom sheets | S | #83 |
| #33 TV error banners and offline banner | Closes the remaining error cases | S/M | — |
| **Core library features** ||||
| #52 Add to playlist from any card, with Undo | Most frequent library action | M | #83 |
| #3 Manage playlists | Backend for #84's menu | M | — |
| #84 Playlist header, search, Diary grouping | 114-film playlists can't be searched | M | #3 |
| #90 Remote swipe pad and pinned volume | The screen used most while the TV is on | M | — |
| #47 TOU.TV availability via TMDB | Better data before search is merged | S/M | — |
| #89 One search for TMDB and TOU.TV | Removes the TOU.TV tab | L | #47 |
| #4 Choose services in Settings | Removes the two `services` lists in the config files | M | — |
| #64 Availability on playlist cards | Needs per-film storage and a background refresh | L | — |
| **Later** ||||
| #102 Seen sessions cleanups | Minor review findings from #93; nothing user-visible is broken | S | — |
| #73 Remembered devices across networks | Only matters at the chalet | M | #71 |
| #74 YouTube search from the phone | Research first | M | — |
| #12 Crave search fallback | The `Lit_` key approach is fragile | M | — |
| #44 VF badge and rental fallback | Nice to have | M | — |
| #32 Letterboxd sync status on the PC | PC only | M | — |
| #91 Share to tvhub | Low priority | M | #52 |
| #22 Share a review to the Facebook group | Low priority | S/M | — |
| #75 TV series alongside films | A whole new content type | XL | #89 |

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
