# Paginate Long Lists — Design

**Date:** 2026-12-24 · **Issue:** #107

## Goal

Long lists load a first page, then more on demand, instead of one request that returns everything. Applies to the five lists that actually grow without bound: playlist entries, the Diary, the TOU.TV catalog, film search (JustWatch), and YouTube search. Search grows past its current hard cap of 10 via an explicit "More results" action; the local lists load more on scroll with a loading row. Scrolling back to a list keeps what was already loaded.

## Approach

A uniform paged envelope on every affected endpoint, with two pagination mechanisms behind it: **offset/limit** for the three SQLite-backed lists, and the **provider's native cursor** for the two external searches. The frontend gets one reusable paged-list store; the only per-list difference is the trigger — a scroll sentinel for local lists, a "More results" button for search.

## Paging contract

Every paged endpoint takes a cursor-ish parameter and returns the same envelope:

```
GET /api/<list>?<params>&limit=<int>
→ { "items": [...], "has_more": bool, "next": "<token>" | null, "total": int | null }
```

- `limit` defaults to 30, server-clamped (local: 1–100; search: 1–50).
- `has_more` is the universal signal: true while another page exists.
- `next` is the token to pass back for the following page. It is **opaque to the frontend**: an offset string for local lists, a provider cursor for search. Each list's own `fetchPage(next)` maps the token to its endpoint's parameter — the local lists parse it back to an integer `offset`, search passes it straight through as the provider `cursor`.
- `total` is the full count for display on local lists; `null` on external search (neither JustWatch nor YouTube reports a reliable total).

### Local lists (offset/limit)

| Endpoint | Order | Cursor |
|---|---|---|
| `GET /api/playlists/{id}` | `position`, `rowid` | `offset` |
| `GET /api/diary` | `watched_date DESC`, `id DESC` | `offset` |
| `GET /api/toutv/titles?kind=` | `rowid` | `offset` |

Parameters: `offset` (default 0), `limit`. Response: `next` is the string of the next offset, or `null`; `total` is a `COUNT(*)`. Implemented as `LIMIT ? OFFSET ?` plus one count query.

The playlist-detail endpoint keeps its current shape, with the list moved into the envelope: `{ playlist: {...}, items: [...], has_more, next, total }`.

### External search (native cursor)

| Endpoint | Provider | Cursor |
|---|---|---|
| `GET /api/search?q=` | JustWatch GraphQL `popularTitles` | `after` (`pageInfo.endCursor`) |
| `GET /api/youtube/search?q=` | YouTube Data API `search.list` | `pageToken` (`nextPageToken`) |

Parameters: `q`, `cursor` (default null), `limit`. Response: `next` is the provider's cursor or `null`; `total` is `null`. `has_more` comes from the provider (`pageInfo.hasNextPage` / presence of `nextPageToken`).

- JustWatch: the `_SEARCH` query's hard-coded `first: 10` becomes parameterized (`first` = page size) with an optional `after`; the client returns `(hits, has_more, end_cursor)`.
- YouTube: add the optional `pageToken` parameter and return `(videos, next_page_token)`.

## Components

| Component | File | Responsibility |
|---|---|---|
| Envelope + param parsing | `src/tvhub/api.py` | `offset`/`cursor`/`limit` parsing + clamping; wrap each list in the envelope |
| Hub list methods | `src/tvhub/core.py` | `playlist`, `diary`, `toutv_titles` take offset/limit; `search`, `youtube_search` take cursor/limit and thread the provider cursor |
| Library queries | `src/tvhub/library.py` | `LIMIT/OFFSET` + `COUNT(*)` variants for playlist entries, diary, TOU.TV titles |
| JustWatch client | `src/tvhub/justwatch.py` | `search` takes `first`/`after`, returns `has_more` + `end_cursor` |
| YouTube client | `src/tvhub/youtube.py` | `search` takes `page_token`, returns `next_page_token` |
| Paged-list store | `frontend/src/lib/pagedList.svelte.ts` | `createPagedList(fetchPage)` — holds `items`/`next`/`hasMore`/`total`/`loadingMore`/`error`; `loadInitial()`, `loadMore()` |
| Scroll sentinel | (small reusable component or store hook) | IntersectionObserver triggers `loadMore()` when a loading row nears the viewport |
| List cache | `frontend/src/lib/listCache.svelte.ts` | extend to hold paged state so back-steps keep loaded items |
| List screens | `Playlists.svelte`, `Diary.svelte`, `TouTv.svelte` | consume the paged store; render a loading row; append pages |
| Search screens | `Lookup.svelte` (+ `lookupState.svelte.ts`), `YouTube.svelte` | "More results" button drives `loadMore()` |
| Frontend API | `frontend/src/lib/api.ts` | typed `Page<T>` return values; new `offset`/`cursor`/`limit` params |

## Data flow

1. Screen mounts → paged store `loadInitial()` → first page (offset 0 / no cursor).
2. Local list: user scrolls near the end → sentinel fires → `loadMore()` appends the next page; a loading row shows while it fetches.
3. Search: user taps "More results" → `loadMore()` appends the next page.
4. Back-step into a film and back out: the paged store's items survive (via `listCache`), and `nav.ts` restores scroll — no refetch, no flash.

## UX

- **Local lists** (playlist entries, Diary, TOU.TV): infinite scroll, a loading row near the end.
- **Search** (film search, YouTube): a "More results" button below the current results; it disappears when `has_more` is false.
- Both show the existing error card on a failed page load; a failed *later* page is retryable in place (button / re-scroll) without dropping what loaded.

## Error handling

Unchanged from today — the same typed client errors and `_ERRORS` mapping. A page that fails mid-list surfaces the error on the loading row / near the "More results" button and can be retried; already-loaded items stay.

## Testing

- `tests/test_api.py`: each paged endpoint — first page, `next`/`has_more` boundaries, offset/limit clamping, empty list.
- `tests/test_justwatch.py`: `after`/`endCursor`/`hasNextPage` parsing; `tests/test_youtube.py`: `pageToken`/`nextPageToken`.
- `frontend/src/lib/pagedList.test.ts`: store append/reset/retry; component tests for the sentinel and the "More results" button.

## Out of scope

- #84 — server-side playlist search/sort and Diary month headers that carry across pages (builds *on* this paging, not part of it).
- #89 — the combined TMDB/TOU.TV search (built with paged results in mind, separately).
- Paginating the playlists *index* and Recommendations — bounded/curated, not long lists.
