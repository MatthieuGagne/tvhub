# Backlog priority

Ordered list of open GitHub issues; work top-down (row order is the priority). GitHub holds the details, this file holds the order.

Keep it current: when an issue closes, delete its row; when one is filed, insert it at its rank. Last full review: 2026-12-24.

| Issue | Why at this rank | Size | Needs |
|---|---|---|---|
| **Next: Letterboxd sync correctness** ||||
| #181 `tvhub --db local` writes into the Turso replica file | Data safety: any `--db local` write can corrupt the prod replica on this machine; small config/CLI fix | S | — |
| #175 Clearing a rating or review in tvhub leaves the old one on Letterboxd | Same edit sync as #138; one API probe for how to clear a field, then a `_patch_body` fix. #162's `--clear-review` needs it | S | — |
| **Quick UX wins** ||||
| #52 Undo after adding to or removing from a playlist or the Diary | All that's left of #52: add-to-playlist on every card and New playlist already shipped | S | — |
| #102 Seen sessions cleanups | Small, nothing blocking | S | — |
| **Recommendation engine v3** (epic #187) ||||
| #188 Evaluation harness and v2 baseline | Every later child is measured against it | S | — |
| #189 Weekly similarity job | Unblocks #190, #191, #192; no visible change | L | — |
| #191 "If you liked" on the film page | First visible win; only needs #189 | M | #189 |
| #190 Retrieval from neighbours | Fixes freshness / dry pool | M | #189 |
| #192 Learned ranker | Hit rate, the top goal | L | #188, #189 |
| #193 Diversity and quotas | Discovery | S | #192 |
| #194 Mood prompt | Steerable feed | L | #190, #192 |
| #195 Feedback labels and v2 cleanup | Keeps learning; removes dead code | S | #192 |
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

Sizes: S ≤ 1 day, M 2–5 days, L 1–2 weeks, XL more.
