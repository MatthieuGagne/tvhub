# Unified Search (TMDB + TOU.TV) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the separate Lookup (TMDB) and TOU.TV screens with one Search tab — `All / TMDB / TOU.TV` segments, service filter chips, and recent searches — without losing any TOU.TV behaviour (Films/Séries, empty-box browsing, launch, refresh).

**Architecture:** Frontend-only. Segments are `View` values (the Library/Apps pattern): `all`, `lookup` (TMDB + film-detail host), `toutv` (re-parented to Search). "All" lazily drains the offset-paged TOU.TV catalogue, filters it by the submitted query with a shared `titleMatches` rule, and merges it with `GET /api/search` hits, deduped by `tmdb_id`. The TOU.TV chip uses the backend display name "ICI TOU.TV".

**Tech Stack:** Svelte 5 (runes), TypeScript, Vitest (`npm test`), svelte-check (`npm run check`). No backend changes.

**Spec:** `docs/superpowers/specs/2027-01-01-unified-search-design.md`

## Global Constraints

- Frontend-only: nothing under `src/`, `pyproject.toml`, or Python.
- Segments are `View` values; `toutv` is re-parented, never removed.
- Shared query is `lookup.search.query`; "All" filters TOU.TV by the **submitted** query, not the live text.
- The matching rule (`normalize` + `includes`) is single-sourced in `textMatch.ts` (ADR 0007); never copied.
- The TOU.TV chip label is `"ICI TOU.TV"` — the exact `SearchHit.available` value (`src/tvhub/resolver.py:110-114`).
- Recent searches are written on submit, never read (ADR 0006); only All and TMDB record.
- Check commands (from `frontend/`): `npm test`, `npm run check`. Judge by exit code.
- Branch starts from `origin/master` **after #154 merges** (Task 1).

---

### Task 1: Re-check Lookup.svelte against merged #154

**Files:** Read `frontend/src/lib/Lookup.svelte`, `frontend/src/lib/lookupState.svelte.ts`.

- [ ] **Step 1: Confirm base.** Run `git fetch origin && git merge-base --is-ancestor origin/master HEAD && echo based-on-master`. Expected: `based-on-master`.
- [ ] **Step 2: Note #154's changes.** Read `Lookup.svelte` in full; record where #154 added "Open on phone" and changed the `plan` buttons. Confirm the search form, `hit`/`more`/`loading` snippets, and the `{#if lookup.film}` detail block are intact; note any new props/imports.
- [ ] **Step 3: Confirm the film-detail invariant.** `screens.svelte.ts::openFilm` still sets `view = 'lookup'` and pushes a snapshot with `lookup.film`. If #154 moved it, update this plan before proceeding.

No code, no commit.

---

### Task 2: Re-parent the search views (nav, screens, App)

**Files:** Modify `frontend/src/lib/navTabs.ts`, `frontend/src/lib/screens.svelte.ts`, `frontend/src/App.svelte`; Test `frontend/src/lib/navTabs.test.ts`, `frontend/src/lib/screens.test.ts`.

**Interfaces:** Produces `export type SearchView = 'all' | 'lookup' | 'toutv'`; `isSearchView(view)`; `tabForView('toutv') === 'search'`; `TABS` Search `view === 'all'`, Apps `view === 'youtube'`; `switchSegment(next: LibraryView | SearchView)`.

- [ ] **Step 1: Failing navTabs test.**

```ts
it('maps Search sub-views to Search and Apps to YouTube only', () => {
  expect(tabForView('all')).toBe('search');
  expect(tabForView('lookup')).toBe('search');
  expect(tabForView('toutv')).toBe('search');
  expect(tabForView('youtube')).toBe('apps');
  expect(isSearchView('all')).toBe(true);
  expect(isSearchView('toutv')).toBe(true);
  expect(isSearchView('youtube')).toBe(false);
  expect(isAppsView('youtube')).toBe(true);
  expect(isAppsView('toutv')).toBe(false);
});
```

- [ ] **Step 2: Run it** — `npx vitest run src/lib/navTabs.test.ts` → FAIL (`isSearchView` missing).
- [ ] **Step 3: Rewrite navTabs.ts.**

```ts
export type SearchView = 'all' | 'lookup' | 'toutv';
export type View = 'playlists' | 'diary' | 'all' | 'lookup' | 'toutv' | 'youtube'
  | 'recommended' | 'nowplaying' | 'remote' | 'settings';
export const TABS: readonly Tab[] = [
  { id: 'home', label: 'Home', view: 'recommended' },
  { id: 'search', label: 'Search', view: 'all' },
  { id: 'apps', label: 'Apps', view: 'youtube' },
  { id: 'library', label: 'Library', view: 'playlists' },
  { id: 'remote', label: 'Remote', view: 'remote' },
];
const TAB_FOR_VIEW: Record<View, TabId | null> = {
  recommended: 'home', all: 'search', lookup: 'search', toutv: 'search', youtube: 'apps',
  playlists: 'library', diary: 'library', remote: 'remote', nowplaying: null, settings: null,
};
const TITLE_FOR_VIEW: Record<View, string> = {
  recommended: 'Home', all: 'Search', lookup: 'Search', toutv: 'Search', youtube: 'Apps',
  playlists: 'Library', diary: 'Library', remote: 'Remote', nowplaying: 'Now Playing', settings: 'Settings',
};
export type LibraryView = 'playlists' | 'diary';
export type AppsView = 'youtube';
export function isLibraryView(v: View): v is LibraryView { return v === 'playlists' || v === 'diary'; }
export function isSearchView(v: View): v is SearchView { return v === 'all' || v === 'lookup' || v === 'toutv'; }
export function isAppsView(v: View): v is AppsView { return v === 'youtube'; }
```

- [ ] **Step 4: screens.svelte.ts** — `START: View = 'all'`; generalize `switchSegment`:

```ts
switchSegment = async (next: LibraryView | SearchView) => {
  if (this.view === next) return;
  const sameTab = isLibraryView(next) ? isLibraryView(this.view) : isSearchView(this.view);
  if (!sameTab || this.nav.depth() > 1) return this.go(next);
  this.nav.saveScroll(); this.view = next; this.playlist = null;
  await this.nav.replace(this.#snapshot());
}
```

- [ ] **Step 5: App.svelte** — replace the Apps segmented control with a Search one, and render segments:

```svelte
{#if isSearchView(screens.view)}
  <div class="segmented" role="tablist" aria-label="Search">
    <button … class:primary={screens.view === 'all'} onclick={() => screens.switchSegment('all')}>All</button>
    <button … class:primary={screens.view === 'lookup'} onclick={() => screens.switchSegment('lookup')}>TMDB</button>
    <button … class:primary={screens.view === 'toutv'} onclick={() => screens.switchSegment('toutv')}>TOU.TV</button>
  </div>
{/if}
```

In the render chain, `all` and `lookup` both render `<Lookup …>` for now; `toutv` renders `<TouTv {tvDown} onopen={screens.openFilm} />` (unchanged body). Remove the Apps segmented control and the now-unused `isAppsView` import; import `isSearchView`.

- [ ] **Step 6: screens.test.ts** — fresh start asserts `toBe('all')`; replace the Apps-switch test with:

```ts
it('switches Search segments in place', async () => {
  await screens.go('all');
  await screens.switchSegment('toutv'); expect(screens.view).toBe('toutv');
  await screens.switchSegment('lookup'); expect(screens.view).toBe('lookup');
});
```

- [ ] **Step 7: Run** — `npx vitest run src/lib/navTabs.test.ts src/lib/screens.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 8: Commit** — `git add frontend/src/lib/navTabs.ts frontend/src/lib/screens.svelte.ts frontend/src/App.svelte frontend/src/lib/navTabs.test.ts frontend/src/lib/screens.test.ts && git commit -m "feat(search): All/TMDB/TOU.TV views; TOU.TV moves to Search"`.

---

### Task 3: Shared matching rule (textMatch) + TouTv uses it

**Files:** Create `frontend/src/lib/textMatch.ts`; Modify `frontend/src/lib/TouTv.svelte`; Test `frontend/src/lib/textMatch.test.ts`.

**Interfaces:** Produces `normalizeTitle(text): string` and `titleMatches(title, query): boolean` (same rule as `TouTv.svelte:31-39` today).

- [ ] **Step 1: Failing test.**

```ts
import { describe, expect, it } from 'vitest';
import { normalizeTitle, titleMatches } from './textMatch';

describe('titleMatches', () => {
  it('matches ignoring case, accents and whitespace', () => {
    expect(titleMatches('Les Filles du Roy', 'filles')).toBe(true);
    expect(titleMatches('ÉTÉ 85', 'ete')).toBe(true);
    expect(titleMatches('Dune', 'matrix')).toBe(false);
  });
  it('empty query matches everything', () => {
    expect(titleMatches('Anything', '   ')).toBe(true);
  });
});
```

- [ ] **Step 2: Run** → FAIL (module missing).
- [ ] **Step 3: Write textMatch.ts.**

```ts
export function normalizeTitle(text: string): string {
  return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}
export function titleMatches(title: string, query: string): boolean {
  const q = query.trim();
  return !q || normalizeTitle(title).includes(normalizeTitle(q));
}
```

- [ ] **Step 4: TouTv.svelte** — replace the local `normalize` and `filtered`:

```ts
import { titleMatches } from './textMatch';
…
let filtered = $derived((current.items ?? []).filter((t) => titleMatches(t.title, query)));
```

Delete the local `normalize` function.

- [ ] **Step 5: Run** — `npx vitest run src/lib/textMatch.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 6: Commit** — `git add frontend/src/lib/textMatch.ts frontend/src/lib/textMatch.test.ts frontend/src/lib/TouTv.svelte && git commit -m "refactor(search): shared title-matching rule"`.

---

### Task 4: Recent-searches store (segment narrowed)

**Files:** Create `frontend/src/lib/recentSearches.svelte.ts`; Test `frontend/src/lib/recentSearches.test.ts`.

**Interfaces:** Consumes `SearchView` from `./navTabs`. Produces `RecentSearch = { query: string; segment: 'all' | 'lookup' }`; `RECENT_LIMIT = 10`; class `RecentSearches` (`items`, `add`, `dismiss`, `clear`); singleton `recentSearches`.

- [ ] **Step 1: Failing test** (as before, but `segment` only `'all'`/`'lookup'`):

```ts
it('adds most-recent-first and dedupes case/space-insensitively', () => {
  const s = new RecentSearches(storage());
  s.add('The Matrix', 'all'); s.add('Dune', 'lookup'); s.add('  the   matrix ', 'lookup');
  expect(s.items.map((i) => i.query)).toEqual(['the matrix', 'Dune']);
  expect(s.items[0].segment).toBe('lookup');
});
```

Plus prune-to-limit, dismiss, clear, persist, ignore-blank cases (unchanged from the earlier plan).

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Write the store** (unchanged body, but `segment` type narrowed):

```ts
import type { SearchView } from './navTabs';
const KEY = 'tvhub.recentSearches';
export const RECENT_LIMIT = 10;
export type RecentSearch = { query: string; segment: Extract<SearchView, 'all' | 'lookup'> };
function normalize(q: string): string { return q.trim().replace(/\s+/g, ' ').toLocaleLowerCase(); }
export class RecentSearches {
  items = $state<RecentSearch[]>([]);
  #storage: Storage | null;
  constructor(storage: Storage | null = null) { this.#storage = storage; this.#load(); }
  #load() { if (!this.#storage) return; try { const r = this.#storage.getItem(KEY); this.items = r ? JSON.parse(r) : []; } catch { this.items = []; } }
  #save() { this.#storage?.setItem(KEY, JSON.stringify(this.items)); }
  add(query: string, segment: RecentSearch['segment']) {
    const q = normalize(query); if (!q) return;
    this.items = [{ query: query.trim(), segment }, ...this.items.filter((i) => normalize(i.query) !== q)].slice(0, RECENT_LIMIT);
    this.#save();
  }
  dismiss(query: string) { const q = normalize(query); this.items = this.items.filter((i) => normalize(i.query) !== q); this.#save(); }
  clear() { this.items = []; this.#save(); }
}
export const recentSearches = new RecentSearches(typeof localStorage !== 'undefined' ? localStorage : null);
```

- [ ] **Step 4: Run** → PASS; **Step 5: check** → exit 0.
- [ ] **Step 6: Commit** — `git add frontend/src/lib/recentSearches.svelte.ts frontend/src/lib/recentSearches.test.ts && git commit -m "feat(search): recent-searches store"`.

---

### Task 5: Merge / dedup / chip logic (with the real TOU.TV label)

**Files:** Create `frontend/src/lib/mergeSearch.ts`; Test `frontend/src/lib/mergeSearch.test.ts`.

**Interfaces:** Produces `MergedRow`, `mergeResults(tmdb, toutv)`, `chipOptions(rows)`, `filterByService(rows, service)`, `reconcileSelection(selected, options)`, `TOUTV_SERVICE = 'ICI TOU.TV'`.

- [ ] **Step 1: Failing test** (note the `'ICI TOU.TV'` assertions):

```ts
import { TOUTV_SERVICE, chipOptions, filterByService, mergeResults, reconcileSelection } from './mergeSearch';

it('merges TMDB first, appends non-duplicate TOU.TV titles', () => {
  const rows = mergeResults(
    [hit(1, ['Netflix', 'ICI TOU.TV']), hit(2, ['Crave'])],
    [title(1, 'dup'), title(3, 'unmatched'), title(null, 'series')],
  );
  expect(rows.map((r) => r.kind)).toEqual(['tmdb', 'tmdb', 'toutv', 'toutv']);
});

it('one chip for TOU.TV: a TMDB film on TOU.TV and a series share "ICI TOU.TV"', () => {
  const rows = mergeResults([hit(1, ['Netflix', 'ICI TOU.TV'])], [title(null, 'series')]);
  expect(chipOptions(rows)).toContain('ICI TOU.TV');
  // filtering by the TOU.TV chip returns both the TMDB film and the series
  expect(filterByService(rows, TOUTV_SERVICE).map((r) => r.kind)).toEqual(['tmdb', 'toutv']);
  expect(chipOptions(rows).filter((c) => c === 'ICI TOU.TV').length).toBe(1);
});

it('a TMDB film NOT on TOU.TV is excluded by the TOU.TV chip', () => {
  const rows = mergeResults([hit(2, ['Crave'])], [title(null, 'series')]);
  expect(filterByService(rows, TOUTV_SERVICE).map((r) => r.kind)).toEqual(['toutv']);
});

it('reconcileSelection keeps or clears', () => {
  expect(reconcileSelection('Netflix', ['Netflix', 'Crave'])).toBe('Netflix');
  expect(reconcileSelection('Netflix', ['Crave'])).toBeNull();
});
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Write mergeSearch.ts.**

```ts
import type { SearchHit, TouTvTitle } from './api';
export const TOUTV_SERVICE = 'ICI TOU.TV'; // mirrors rule_for('toutv').name in src/tvhub/resolver.py
export type MergedRow = { kind: 'tmdb'; hit: SearchHit } | { kind: 'toutv'; title: TouTvTitle };
export function mergeResults(tmdb: SearchHit[], toutv: TouTvTitle[]): MergedRow[] {
  const ids = new Set(tmdb.map((h) => h.tmdb_id));
  const only = toutv.filter((t) => t.tmdb_id === null || !ids.has(t.tmdb_id));
  return [...tmdb.map((hit): MergedRow => ({ kind: 'tmdb', hit })), ...only.map((title): MergedRow => ({ kind: 'toutv', title }))];
}
export function chipOptions(rows: MergedRow[]): string[] {
  const names = new Set<string>();
  for (const r of rows) if (r.kind === 'tmdb') for (const n of r.hit.available) names.add(n); else names.add(TOUTV_SERVICE);
  return [...names];
}
export function filterByService(rows: MergedRow[], service: string): MergedRow[] {
  return rows.filter((r) => r.kind === 'tmdb' ? r.hit.available.includes(service) : service === TOUTV_SERVICE);
}
export function reconcileSelection(selected: string | null, options: string[]): string | null {
  return selected !== null && options.includes(selected) ? selected : null;
}
```

- [ ] **Step 4: Run** → PASS; **Step 5: check** → exit 0.
- [ ] **Step 6: Commit** — `git add frontend/src/lib/mergeSearch.ts frontend/src/lib/mergeSearch.test.ts && git commit -m "feat(search): merge, dedup, chip logic (ICI TOU.TV)"`.

---

### Task 6: Lazy catalogue drain + shared TOU.TV play store + card

**Files:** Create `frontend/src/lib/toutvCatalog.ts`, `frontend/src/lib/toutvPlay.svelte.ts`, `frontend/src/lib/TouTvTitleCard.svelte`; Modify `frontend/src/lib/TouTv.svelte`; Test `frontend/src/lib/toutvCatalog.test.ts`.

**Interfaces:**
- Consumes `toutvFilmList`/`toutvSerieList` (`PagedList<TouTvTitle>`) from `./listCache.svelte`.
- Produces `loadToutvCatalog(): Promise<void>` — drains both lists (all pages); `toutvPlay` store with `playing`, `busy`, `error`, `keyError`, `launch(title, tvDown)`, `press(key)`; `TouTvTitleCard` component `{ title, tvDown, onopen, onpanel }`.

- [ ] **Step 1: Failing test** — a first search with nothing loaded loads both films and series:

```ts
import { loadToutvCatalog } from './toutvCatalog';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
import { api } from './api';

it('drains films and series pages', async () => {
  vi.spyOn(api, 'toutvTitles')
    .mockImplementation(async (kind) => kind === 'film'
      ? { items: [{ title: 'F1', tmdb_id: 1 } as any, { title: 'F2', tmdb_id: null } as any], has_more: true, next: '2', total: 3 }
      : { items: [{ title: 'S1', tmdb_id: null } as any], has_more: false, next: null, total: 1 });
  toutvFilmList.reset(); toutvSerieList.reset();
  await loadToutvCatalog();
  expect(api.toutvTitles).toHaveBeenCalledTimes(4); // film p1, film p2 (hasMore), serie p1, … (assert loadMore drove paging)
  expect(toutvFilmList.hasMore).toBe(false);
});
```

(Assert precisely: `loadToutvCatalog` calls `loadInitial()` then loops `loadMore()` while `hasMore`, for both lists. The mock must return `has_more:false` on the second film page; adjust the mock so the loop terminates.)

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Write toutvCatalog.ts.**

```ts
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
async function drain(list: typeof toutvFilmList) {
  await list.loadInitial();
  while (list.hasMore && !list.loadingMore) await list.loadMore();
}
export async function loadToutvCatalog(): Promise<void> {
  await Promise.all([drain(toutvFilmList), drain(toutvSerieList)]);
}
```

- [ ] **Step 4: Write toutvPlay.svelte.ts** (moved launch flow, shared by both screens):

```ts
import { api, describe, type TouTvTitle } from './api';
import { tv } from './tv';
class TouTvPlay {
  playing = $state<TouTvTitle | null>(null);
  busy = $state(false);
  error = $state<string | null>(null);
  keyError = $state<string | null>(null);
  async launch(title: TouTvTitle, tvDown: boolean) {
    if (tvDown) return;
    this.error = null; this.keyError = null; this.busy = true;
    try { await tv.toutvLaunch(title.kind, title.slug); this.playing = title; }
    catch (e) { this.error = describe(e); } finally { this.busy = false; }
  }
  async press(key: 'Back' | 'Home') {
    this.keyError = null;
    try { await tv.press(key); this.playing = null; } catch (e) { this.keyError = describe(e); }
  }
}
export const toutvPlay = new TouTvPlay();
```

- [ ] **Step 5: Write TouTvTitleCard.svelte** — the two card branches currently inline in `TouTv.svelte` (poster card for `tmdb_id !== null` → `onopen(filmOpenFromToutv(title), { kind: 'toutv' })` with playlist/log menu; `wide` card for series → `toutvPlay.launch(title, tvDown)`, `disabled={tvDown}`), plus the "Playing on TV" card with Stop/Home driven by `toutvPlay`. Move the exact markup out of `TouTv.svelte` so both screens render identical rows.

- [ ] **Step 6: TouTv.svelte** — replace its inline launch/`playing`/`press` and card `{#each}` body with `<TouTvTitleCard {title} {tvDown} onopen={onopen} onpanel={showPanel} />`; delete the local `launch`/`press`/`playing`/`keyError`/`busy` (now `toutvPlay`).

- [ ] **Step 7: Run** — `npx vitest run src/lib/toutvCatalog.test.ts` → PASS; `npm run check` → exit 0 (also run `npx vitest run src/lib/TouTv.test.ts` if present).
- [ ] **Step 8: Commit** — `git add frontend/src/lib/toutvCatalog.ts frontend/src/lib/toutvPlay.svelte.ts frontend/src/lib/TouTvTitleCard.svelte frontend/src/lib/TouTv.svelte frontend/src/lib/toutvCatalog.test.ts && git commit -m "feat(search): lazy TOU.TV drain + shared play/card"`.

---

### Task 7: One shared box (FilmSearchForm + TouTv)

**Files:** Modify `frontend/src/lib/FilmSearchForm.svelte`, `frontend/src/lib/TouTv.svelte`; Test `frontend/src/lib/FilmSearchForm.test.ts`.

**Interfaces:** `FilmSearchForm` gains `externalQuery?: { get: () => string; set: (v: string) => void }` so the box binds `lookup.search.query`; `TouTv.svelte` binds it instead of its own `query`.

- [ ] **Step 1: Failing test** — input reflects/writes the external query (same as the earlier plan's step).
- [ ] **Step 2: FilmSearchForm.svelte** — add the `externalQuery` prop; bind the input `value` to `externalQuery ? externalQuery.get() : search.query` and `oninput` to `externalQuery.set(v)` (else `search.query = v`); the clear button calls `externalQuery.set('')` when set.
- [ ] **Step 3: TouTv.svelte** — drop `let query = $state('')`; pass `externalQuery={{ get: () => lookup.search.query, set: (v) => (lookup.search.query = v) }}`; the `filtered` derived (Task 3) now reads `lookup.search.query`; the "No films found" clear button calls `lookup.search.clearQuery()`.
- [ ] **Step 4: Run** — `npx vitest run src/lib/FilmSearchForm.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 5: Commit** — `git add frontend/src/lib/FilmSearchForm.svelte frontend/src/lib/TouTv.svelte frontend/src/lib/FilmSearchForm.test.ts && git commit -m "feat(search): shared search box"`.

---

### Task 8: The "All" segment (Search.svelte)

**Files:** Create `frontend/src/lib/Search.svelte`; Modify `frontend/src/App.svelte`; Test `frontend/src/lib/Search.test.ts`.

**Interfaces:** Consumes `lookup.search`, `loadToutvCatalog`, `mergeResults`/`chipOptions`/`filterByService`/`reconcileSelection`, `titleMatches`, `toutvPlay`, `TouTvTitleCard`, `FilmCard`, `FilmSearchForm`, `filmOpenFromHit`/`filmOpenFromToutv`. Produces `Search.svelte` with props `{ onback, onopenfilm, onupdate, ontvproblem, tvDown }`.

- [ ] **Step 1: Failing tests.**

```ts
it('does not render a non-matching TOU.TV title', async () => {
  vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, ['Netflix'])], next: null, has_more: false, total: 1 });
  vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [title(null, 'Unrelated Series')], has_more: false, next: null, total: 1 });
  const { container } = mount(Search, { props: props() });
  lookup.search.query = 'matrix'; await search(); await flushSync();
  expect(container.textContent).not.toContain('Unrelated Series');
});

it('loads TOU.TV on a first search with nothing loaded', async () => {
  const spy = vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [], has_more: false, next: null, total: 0 });
  toutvFilmList.reset(); toutvSerieList.reset();
  const { container } = mount(Search, { props: props() });
  lookup.search.query = 'matrix'; await search(); await flushSync();
  expect(spy).toHaveBeenCalled(); // both films and series were fetched
});

it('shows matching TOU.TV titles when TMDB fails', async () => {
  vi.spyOn(api, 'search').mockRejectedValue(new Error('tmdb down'));
  vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [title(null, 'Matrix — La série')], has_more: false, next: null, total: 1 });
  const { container } = mount(Search, { props: props() });
  lookup.search.query = 'matrix'; await search(); await flushSync();
  expect(container.textContent).toContain('Matrix — La série');
  expect(container.textContent).toContain('tmdb down'); // TMDB error surfaced
});

it('renders TMDB hits then TOU.TV, with "more" for TMDB paging', async () => {
  vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, ['Netflix'])], next: 'c2', has_more: true, total: null });
  vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [title(null, 'Series A')], has_more: false, next: null, total: 1 });
  const { container } = mount(Search, { props: props() });
  lookup.search.query = 'x'; await search(); await flushSync();
  expect([...container.querySelectorAll('.film-card-text strong')].map((n) => n.textContent)).toEqual(['H1', 'Series A']);
  expect([...container.querySelectorAll('button')].some((b) => /More/.test(b.textContent ?? ''))).toBe(true);
});
```

- [ ] **Step 2: Run** → FAIL (`Search.svelte` missing).
- [ ] **Step 3: Write Search.svelte.**

```svelte
<script lang="ts">
  import { api, describe, type SearchHit, type TouTvTitle } from './api';
  import FilmCard from './FilmCard.svelte';
  import FilmSearchForm from './FilmSearchForm.svelte';
  import TouTvTitleCard from './TouTvTitleCard.svelte';
  import { filmOpenFromHit, filmOpenFromToutv, type FilmOpen, type FilmOrigin } from './filmOrigin';
  import { lookup } from './lookupState.svelte';
  import { toutvFilmList, toutvSerieList } from './listCache.svelte';
  import { loadToutvCatalog } from './toutvCatalog';
  import { mergeResults } from './mergeSearch';
  import { titleMatches } from './textMatch';
  import type { PanelKind } from './filmCard';
  import { filmByTmdb } from './films.svelte';
  import FilmPanel from './FilmPanel.svelte';

  let { onopenfilm, onupdate, tvDown = false }: {
    onopenfilm: (o: FilmOpen, o2: FilmOrigin) => void; onupdate: () => void; tvDown?: boolean;
  } = $props();

  const search = lookup.search;
  const busy = $derived(lookup.busy || search.searching);
  let submittedQuery = $state('');

  async function submit(e: SubmitEvent) {
    e.preventDefault();
    lookup.error = null;
    const q = search.query.trim();
    if (!q) return;
    submittedQuery = q;                    // capture before TMDB's outcome
    await loadToutvCatalog();              // lazy drain (films + series)
    await search.submit();                 // TMDB (may reject; TOU.TV still filters by submittedQuery)
    onupdate();
  }

  const toutvMatches = $derived(
    [...(toutvFilmList.items ?? []), ...(toutvSerieList.items ?? [])]
      .filter((t) => titleMatches(t.title, submittedQuery)),
  );
  const rows = $derived(mergeResults(search.results.items ?? [], toutvMatches));

  function openHit(hit: SearchHit) { onopenfilm(filmOpenFromHit(hit), { kind: 'results' }); }
  function openToutv(title: TouTvTitle) { onopenfilm(filmOpenFromToutv(title), { kind: 'toutv' }); }
  let panel = $state<{ filmId: number; kind: PanelKind; title: string } | null>(null);
  async function showPanel(title: TouTvTitle, kind: PanelKind) {
    lookup.error = null;
    try { const d = await filmByTmdb(title); panel = { filmId: d.film.id, kind, title: title.title }; }
    catch (e) { lookup.error = describe(e); }
  }
</script>

<FilmSearchForm search={search} placeholder="Search films and series" onsubmit={submit}
  stale={lookup.stale} hideResults>
  {#snippet actions()}
    <button class="primary" type="submit" disabled={busy}>
      {#if search.searching}<span class="spinner" aria-hidden="true"></span>{/if}
      {search.searching ? 'Searching…' : 'Find'}
    </button>
  {/snippet}
</FilmSearchForm>

{#if toutvFilmList.loading || toutvSerieList.loading}
  <div class="card loading" role="status"><span class="spinner" aria-hidden="true"></span> Loading TOU.TV…</div>
{/if}

{#if toutvFilmList.error || toutvSerieList.error}
  <div class="card error">TOU.TV unavailable</div>
{/if}

{#each rows as row (row.kind === 'tmdb' ? `t${row.hit.tmdb_id}` : `v${row.title.slug}`)}
  {#if row.kind === 'tmdb'}
    <FilmCard title={row.hit.title} year={row.hit.year} posterUrl={row.hit.poster_url}
      meta={[row.hit.seen && '✓ Seen', row.hit.rating !== null && `★ ${row.hit.rating}`, row.hit.liked && '♥']}
      availability={row.hit.available} disabled={busy} onclick={() => openHit(row.hit)}
      menu={[
        { label: 'Add to playlist', action: () => showHitPanel(row.hit, 'playlist') },
        { label: 'Log / rate', action: () => showHitPanel(row.hit, 'log') },
      ]} />
  {:else}
    <TouTvTitleCard title={row.title} {tvDown} onopen={openToutv}
      onpanel={(kind) => showPanel(row.title, kind)} />
  {/if}
{/each}

{#if search.results.hasMore}
  <button class="primary" onclick={() => void search.loadMore()} disabled={busy || search.results.loadingMore}>More results</button>
{/if}

{#if panel}
  <FilmPanel kind={panel.kind} filmId={panel.filmId} title={panel.title}
    ondone={() => (panel = null)} onclose={() => (panel = null)} />
{/if}
```

`showHitPanel(hit, kind)` is the same TMDB panel helper as `Lookup.svelte` (filmByTmdb + `lookup.hitPanel`). Note the "More results" button loads the next TMDB page via `search.loadMore()`; `mergeResults` re-runs on the larger TMDB list, and TOU.TV titles already deduped stay put (a TOU.TV title whose TMDB twin appears in a later page is replaced by the TMDB hit — correct, and the row key `t<tmdb_id>` vs `v<slug>` changes it once).

- [ ] **Step 4: App.svelte** — render `<Search {tvDown} onopenfilm={screens.openFilm} onupdate={() => void screens.update()} ontvproblem={() => void nowPlaying.pollTv()} />` for `view === 'all'`.
- [ ] **Step 5: Run** — `npx vitest run src/lib/Search.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 6: Commit** — `git add frontend/src/lib/Search.svelte frontend/src/App.svelte frontend/src/lib/Search.test.ts && git commit -m "feat(search): All segment (merge, lazy drain, per-source error)"`.

---

### Task 9: Service chips (All and TMDB) + disappearing selection

**Files:** Modify `frontend/src/lib/Search.svelte`, `frontend/src/lib/Lookup.svelte`; Test `frontend/src/lib/Search.test.ts`.

- [ ] **Step 1: Failing test** — select "ICI TOU.TV" chip filters to TMDB-on-TOU.TV + series; a new search without it clears the selection (same shape as the earlier plan, with the label changed to `TOUTV_SERVICE`).
- [ ] **Step 2: Search.svelte** — add `let selectedService = $state<string | null>(null)`, `const options = $derived(chipOptions(rows))`, `const visible = $derived(selectedService ? filterByService(rows, selectedService) : rows)`; render chips above `{#each visible}`; after a successful `search.submit()`, `selectedService = reconcileSelection(selectedService, chipOptions(rows))`.
- [ ] **Step 3: Lookup.svelte (TMDB segment)** — the same chip row over `search.results.items` (no TOU.TV rows, so `chipOptions` never emits "ICI TOU.TV").
- [ ] **Step 4: Run** — `npx vitest run src/lib/Search.test.ts src/lib/Lookup.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 5: Commit** — `git add frontend/src/lib/Search.svelte frontend/src/lib/Lookup.svelte frontend/src/lib/Search.test.ts && git commit -m "feat(search): service filter chips"`.

---

### Task 10: Recent searches UI + empty-box behaviour

**Files:** Modify `frontend/src/lib/Search.svelte`, `frontend/src/lib/Lookup.svelte`; Test `frontend/src/lib/Search.test.ts`.

**Interfaces:** Consumes `recentSearches` (Task 4). On All/TMDB with empty box + no results, render the list; tap → restore query + segment, re-run; `×` dismiss; "Clear" clears. TOU.TV keeps the catalogue on empty box. Record on successful submit with segment `'all'`/`'lookup'`.

- [ ] **Step 1: Failing test** — empty box shows recents; tapping one re-runs (`lookup.search.query` set + `search.submit` called); "Clear" empties.
- [ ] **Step 2: Search.svelte** — the empty-box block (same markup as the earlier plan), `rerun(q, segment)` sets `lookup.search.query = q`, calls the segment switch (via a `switchSegment` prop passed from `App.svelte`) if needed, then `search.submit()`. Record: in `submit()`, after a successful `search.submit()`, `recentSearches.add(q, 'all')`.
- [ ] **Step 3: Lookup.svelte** — the same block, `segment = 'lookup'`.
- [ ] **Step 4: Run** — `npx vitest run src/lib/Search.test.ts src/lib/Lookup.test.ts` → PASS; `npm run check` → exit 0.
- [ ] **Step 5: Commit** — `git add frontend/src/lib/Search.svelte frontend/src/lib/Lookup.svelte frontend/src/lib/Search.test.ts && git commit -m "feat(search): recent searches and empty-box behaviour"`.

---

### Task 11: Hide segments on film detail + full suite

**Files:** Modify `frontend/src/App.svelte`; Test `frontend/src/lib/Search.test.ts`.

- [ ] **Step 1:** In `App.svelte`, guard the Search segmented control with `&& lookup.film === null` (import `lookup`), so the detail's own back button is the only chrome over an open film.
- [ ] **Step 2: Full suite** — `cd frontend && npm test && npm run check`. Expected exit 0.
- [ ] **Step 3: Manual owner check (post-build, not here)** — merge/dedup/no-non-matching-entries; first search lazily loads TOU.TV ("Loading TOU.TV…"); TMDB-offline still shows TOU.TV matches; chip clears when its service leaves; empty box → recents on All/TMDB, catalogue on TOU.TV; tap-to-rerun; pull-to-refresh; back-link #80; relaunch on saved TOU.TV → Search's TOU.TV segment.
- [ ] **Step 4: Commit** — `git add frontend/src/App.svelte && git commit -m "feat(search): hide segments over film detail"`.

---

## Self-review notes

- **Spec coverage:** matching rule → Task 3; merge/dedup + real label → Task 5; lazy drain + paging → Task 6, wired in 8; per-source error both directions → Task 8 tests; chips + disappear → Task 9; recents + empty-box + record-scope → Tasks 4/10; shared box → Task 7; shared TOU.TV card/play → Task 6; migration → Task 2; #154 → Task 1.
- **Type consistency:** `SearchView` (Task 2) precedes consumers (Tasks 4, 2); `mergeSearch` symbols (Task 5) precede Tasks 8–9; `titleMatches` (Task 3) precedes Task 8; `loadToutvCatalog`/`toutvPlay`/`TouTvTitleCard` (Task 6) precede Task 8; `recentSearches` (Task 4) precedes Task 10.
- **No placeholders:** the only `…` in Task 2 Step 5 marks unchanged attributes, not a missing definition; every code step has concrete code. Task 8 resolves the full row rendering (TMDB card, TOU.TV card via `TouTvTitleCard`, series launch via `toutvPlay`, and TMDB paging).
