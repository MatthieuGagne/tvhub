# One Search for TMDB and TOU.TV, with Recent Searches — Design

**Date:** 2027-01-01 · **Issue:** #89 · **Classification:** architectural · **Status:** owner-approved (v2 — plan-review fixes)

## Goal

One search screen that finds a title across TMDB (JustWatch) and TOU.TV from a single box, with
`All / TMDB / TOU.TV` segments, service filter chips, and recent searches shown while the box is
empty. Opening a result keeps the back-link pattern from #80.

## Decisions (owner-approved, 2027-01-01)

1. **TOU.TV lives only in Search.** It leaves the Apps tab; Apps keeps YouTube. One TOU.TV surface.
2. **Tapping a recent search runs it again** — the query is restored into the box and the search
   re-runs. No scroll-position restore.
3. **"All" orders TMDB hits first**, then TOU.TV-only titles appended.
4. **Service chips self-populate** from the union of service names in the current results.
5. **10 recent searches**, deduped, most-recent-first.
6. **YouTube stays out** of the unified search.

## Current state (what changed since the ticket)

Verified against `origin/master` at `a1d0c6f`:

- **"Lookup and TOU.TV are two separate tabs"** — *changed*: Lookup is the Search tab
  (`frontend/src/lib/navTabs.ts:8`); TOU.TV is an Apps segment shared with YouTube (`navTabs.ts:9`,
  `TAB_FOR_VIEW` maps both to `apps` at `navTabs.ts:26-27`).
- **"different layouts / loading / a separate Refresh"** — *still hold*: Lookup renders server
  `SearchHit`s (`Lookup.svelte`); TOU.TV renders a Films/Séries toggle + instant client-side filter
  over the scraped catalogue, with `PullToRefresh` re-scraping via `api.toutvRefresh()`
  (`TouTv.svelte`).
- **"finding a title again means retyping it"** — *still holds*: no recent-search storage; the only
  `localStorage` keys are devices, settings, and nav/list caches.

None of the proposed behaviours exist yet. Dependencies #47, #107, #81 are landed.

## Behaviour the owner will see

One Search screen with three segments:

- **One search box** bound to a single shared query (`lookup.search.query`); switching segment keeps
  the text.
- **Segments** (each a `View`, like Library's Playlists/Diary):
  - **TMDB** (`lookup`) — `GET /api/search` hits, **Find** to run the server search.
  - **TOU.TV** (`toutv`) — the Films/Séries toggle, instant filter, `PullToRefresh`, launch. No Find
    button.
  - **All** (`all`) — TMDB hits and TOU.TV matches merged and deduplicated; **Find** runs the TMDB
    search while TOU.TV contributes its client-side matches.
- **Empty box:** All and TMDB show **recent searches**; TOU.TV shows the **catalogue**. They never
  compete — they are shown by different segments.
- **Recent searches** (All/TMDB, empty box): most-recent-first, each with `×` to dismiss and a
  "Clear" affordance. Tapping one restores the query and its segment, then re-runs.
- **Service filter chips** (All and TMDB only): toggle one subscribed service; selecting one filters
  results to titles available on it. Chips are the union of `SearchHit.available` values; TOU.TV-only
  titles are tagged with the same label the backend uses, so one chip covers them.
- **Opening a result** keeps the #80 back-link; Back returns labelled to the segment you were on.

## Approach

### The one matching rule (shared, not copied)

TOU.TV's client-side filter today lives in `TouTv.svelte` (a `normalize` + `includes` match on the
title, `frontend/src/lib/TouTv.svelte:31-39`). This rule is **extracted to a shared helper**
(`frontend/src/lib/textMatch.ts`: `normalizeTitle(text)` and `titleMatches(title, query)`) and used
by both `TouTv.svelte` and the "All" segment, so the two copies cannot drift (ADR 0007: the matching
rule is owned once, where it is acted on).

### The merge ("All")

"All" is a **client-side merge** of two already-available lists, not a new endpoint:

1. Filter the TOU.TV catalogue (films and series) by the **submitted** query using `titleMatches`.
2. Show TMDB hits first (ranked as JustWatch returns them).
3. Append TOU.TV titles whose `tmdb_id` is **not** among the TMDB hits (series always — they have
   no `tmdb_id` — plus films the backend couldn't match to TMDB).

**Deduplication** is by `tmdb_id` (the backend already marks matched TOU.TV films via
`available` containing the TOU.TV name). Known limitation: an unmatched TOU.TV film (no `tmdb_id`)
whose TMDB twin has a different spelling can appear twice — accepted (ADR 0007: only the backend can
match titles reliably).

**Which query "All" filters by, and staleness.** TOU.TV matches use the query the user last
**submitted** (the text at Find time), captured in `Search.svelte` as `submittedQuery` — not the
live `search.query`. This keeps TOU.TV matches in lockstep with TMDB results when TMDB succeeds, and
still shows TOU.TV matches for the attempted query when TMDB fails (see Per-source). While the box
text differs from `submittedQuery`, the whole result set is dimmed as stale — the same
`isStale`/`stale` mechanism Lookup already uses. (The TOU.TV *segment* keeps its instant live filter;
that is its established behaviour.)

### Lazy loading and paging ("All" must see the whole catalogue)

`toutvFilmList` / `toutvSerieList` are offset-paged (`createPagedList` in
`frontend/src/lib/pagedList.svelte.ts`; the backend pages at most 100 per call with a `total`,
`src/tvhub/schemas.py:33-38`, `src/tvhub/api.py:365-367`). They are loaded only when the user opens
the TOU.TV segment (`TouTv.svelte` `onMount` loads films only). So "All" must, on first search,
**lazily load and drain both lists** (films *and* series, all pages until `hasMore` is false) before
filtering — a partially loaded list would silently miss titles. The drain is a one-time cost per
session (the lists are cached until a tab switch clears them via `clearListCaches`).

### Service chips and the disappearing selection

`SearchHit.available` holds **display names**, not ids: the TOU.TV service's name is **"ICI TOU.TV"**
(`src/tvhub/resolver.py:110-114`; `_service_names` adds the id `"toutv"` and `ranked_service_names`
maps it to the name, `src/tvhub/core.py:353-361` + `resolver.py:350-360`). The plan must therefore
tag TOU.TV-only titles with **"ICI TOU.TV"** (a single frontend constant mirroring that name), so a
TMDB film on TOU.TV and a TOU.TV-only series group under **one** chip — otherwise "TOU.TV" vs
"ICI TOU.TV" would produce two chips and miss TMDB films on TOU.TV. The chips are the union of
`available` values; a selection is cleared when a new search's results no longer contain it
(`reconcileSelection`), so a filter with no matches never shows a silently-empty list.

### Per-source loading and error

"All" reports each source independently:

- **TMDB** keeps its `searching`/`error` state (`FilmSearch`).
- **TOU.TV** shows a "Loading TOU.TV…" line while the drain is in progress, a "TOU.TV unavailable"
  card if the scrape failed, and otherwise contributes its matches.
- **TMDB fails, TOU.TV still shows:** because TOU.TV filtering keys off `submittedQuery` (captured at
  Find time, before TMDB's outcome), a failed TMDB search still renders TOU.TV matches for the typed
  query alongside the TMDB error. Each segment shows only its own source's state; "All" shows both.

### Recent searches

A `localStorage`-backed store (10 entries, deduped case/space-insensitively, most-recent-first,
per-item dismiss + clear). **Only All and TMDB record** — they have an explicit submit. TOU.TV's live
filter has no submit moment (recording every keystroke would spam), so it never records; the store's
`segment` field is `'all' | 'lookup'` only. Tapping restores the query and segment, then re-runs.
Written on submit (a user-initiated write), so no GET changes state (ADR 0006).

### Where the TOU.TV Refresh goes

Stays as `PullToRefresh` inside the **TOU.TV** segment (the catalogue is still browsable there).

### Component shape

Segments-as-views (Library's Playlists/Diary pattern): `all` (new, `START`), `lookup` (TMDB +
film-detail host, unchanged), `toutv` (re-parented to Search), `youtube` (Apps only). `toutv` is
re-parented, not removed, so no saved nav state goes blank — `tabForView('toutv')` returns `'search'`
(see below).

### Navigation migration

- `tabForView('toutv')` → `'search'`, so a restored `toutv` screen highlights Search and renders the
  TOU.TV segment — the right place, not a blank screen.
- `createNav` already drops saved stacks whose `version` differs (`frontend/src/lib/nav.ts`).
- The only removed entry point is the Apps segmented control's TOU.TV button; Apps renders YouTube
  directly.

## Alternative rejected

**A server-side `/api/toutv/search` + a merged `/api/search`.** Rejected: TOU.TV is already scraped
and client-side-filtered; a new endpoint would move the filter to the backend for no correctness
gain, needs a schema change (ADR 0004), and adds a round-trip. The merge is presentational.

## ADRs

- **Relies on ADR 0007**: the TMDB↔TOU.TV match is a backend rule; the app only presents it. The
  shared `titleMatches` helper makes the *client's* one matching rule single-sourced.
- **Relies on ADR 0004**: consumes `SearchHit.available` and `TouTvTitle.tmdb_id` unchanged.
- **Relies on ADR 0006**: recent searches written on submit, not read.
- **Relies on ADR 0005**: no new SQL.

No ADR is contradicted.

## Risks

- **Catalogue drain**: "All" drains the full TOU.TV catalogue (films + series, all pages) once per
  session. It is lazy (only on the first "All" search) and cached until a tab switch.
- **Duplicate titles**: unmatched TOU.TV films can double a TMDB hit — accepted.
- **"ICI TOU.TV" label is backend data**: the frontend mirrors the backend display name in one
  constant; if the backend ever renames it, the chip and the `available` badge already diverge
  (the badge shows the backend's name, the chip ours), so the constant must be updated in step.
- **Overlap with #154**: #154 is built **first** and changes `Lookup.svelte`'s plan buttons; start
  from `origin/master` after #154 merges and re-check `Lookup.svelte` as the plan's first task.

## Files changed

- `frontend/src/lib/textMatch.ts` (new) — `normalizeTitle`, `titleMatches` (shared matching rule).
- `frontend/src/lib/mergeSearch.ts` (new) — `MergedRow`, `mergeResults`, `chipOptions`,
  `filterByService`, `reconcileSelection`, and the `TOUTV_SERVICE = 'ICI TOU.TV'` constant.
- `frontend/src/lib/toutvCatalog.ts` (new) — `loadToutvCatalog()` drains both lists (films + series).
- `frontend/src/lib/navTabs.ts` — add `all`; re-parent `toutv`/`lookup` to Search; Apps = `youtube`.
- `frontend/src/lib/screens.svelte.ts` — `START = 'all'`; `switchSegment` handles Search views.
- `frontend/src/App.svelte` — Search segmented control; drop the Apps control; render segments.
- `frontend/src/lib/Search.svelte` (new) — the "All" segment (merge, chips, recent searches,
  per-source loading/error, `submittedQuery`).
- `frontend/src/lib/Lookup.svelte` — TMDB segment + film-detail host (post-#154 re-check).
- `frontend/src/lib/TouTv.svelte` — bind shared query; use `titleMatches`; keep kind toggle +
  `PullToRefresh` + launch.
- `frontend/src/lib/FilmSearchForm.svelte` — shared-box mode.
- `frontend/src/lib/recentSearches.svelte.ts` (new) — store (segment ∈ `'all' | 'lookup'`).
- Tests: `textMatch.test.ts`, `mergeSearch.test.ts`, `recentSearches.test.ts`,
  `toutvCatalog.test.ts`, `Search.test.ts` (new); update `Lookup.test.ts`, `navTabs.test.ts`,
  `screens.test.ts`, `FilmSearchForm.test.ts`.

## Testing

- **Unit:** `titleMatches` (accents/case/whitespace); merge order + dedup by `tmdb_id`; a
  non-matching TOU.TV title does not appear; chip union uses "ICI TOU.TV" and one chip for both a
  TMDB film on TOU.TV and a TOU.TV series; `reconcileSelection`; recent-store add/dedupe/prune/
  dismiss/clear/persist; `loadToutvCatalog` drains both lists on a first search with nothing loaded;
  per-source error (TMDB fails → TOU.TV matches still show, and vice-versa); segment switching.
- **Owner checks on PC/phone:** type a query → "All" merges TMDB (with "ICI TOU.TV" badges) and
  matching TOU.TV titles, no duplicates, no non-matching catalogue entries; first search loads TOU.TV
  lazily (a "Loading TOU.TV…" line); kill the network for TMDB and confirm TOU.TV matches still
  appear; pick a chip and see it clear when its service leaves the next results; empty box → recent
  searches on All/TMDB, catalogue on TOU.TV; tap a recent search to re-run; pull-to-refresh on TOU.TV;
  open a result → Back labelled (#80); relaunch on a saved TOU.TV screen → Search's TOU.TV segment.

## Open questions (owner only — not blocking)

1. **The chip label is "ICI TOU.TV"** (the backend's display name), while the segment and origin
   back-label say "TOU.TV". Should the chips use "ICI TOU.TV" (consistent with the `available` badge,
   recommended) or "TOU.TV" (consistent with the segment label, but then two distinct labels exist in
   the app)? This is a pre-existing naming inconsistency, surfaced here because the chip must match
   `available`.
