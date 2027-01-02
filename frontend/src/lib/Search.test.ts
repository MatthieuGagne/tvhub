import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, type SearchHit, type TouTvTitle } from './api';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
import { emptyLookupSnapshot, lookup } from './lookupState.svelte';
import { recentSearches } from './recentSearches.svelte';
import Search from './Search.svelte';

const hit = (tmdbId: number, title: string, available: string[] = []): SearchHit =>
  ({ tmdb_id: tmdbId, justwatch_id: `jw${tmdbId}`, title, year: 2000, poster_url: null, available, seen: false, rating: null, liked: false }) as SearchHit;

const title = (name: string, tmdbId: number | null = null): TouTvTitle =>
  ({ kind: 'film', slug: name.replace(/\s+/g, '-'), key: name, title: name, info: '', tier: '', image_url: '', tmdb_id: tmdbId, year: null, poster_url: null }) as TouTvTitle;

let destroy: (() => void) | null = null;

beforeEach(() => {
  vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [], has_more: false, next: null, total: 0 });
  recentSearches.clear();
  toutvFilmList.reset();
  toutvSerieList.reset();
});

afterEach(() => {
  destroy?.();
  destroy = null;
  lookup.restore(emptyLookupSnapshot());
  toutvFilmList.reset();
  toutvSerieList.reset();
  recentSearches.clear();
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

function mountSearch(extra: { switchSegment?: (next: string) => void } = {}) {
  const component = mount(Search, {
    target: document.body,
    props: { onopenfilm: () => {}, onupdate: () => {}, tvDown: false, switchSegment: extra.switchSegment ?? (() => {}) },
  });
  destroy = () => unmount(component);
  flushSync();
}

async function submit(query: string) {
  const input = document.body.querySelector<HTMLInputElement>('input')!;
  input.value = query;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  flushSync();
  document.body.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  await vi.waitFor(() => expect(document.body.querySelector('input')).toBeTruthy());
}

describe('Search "All" segment', () => {
  it('shows no TOU.TV titles before a search, and does not load the catalogue', () => {
    vi.spyOn(api, 'toutvTitles').mockImplementation(async (kind) =>
      kind === 'serie'
        ? { items: [title('Matrix — la série')], has_more: false, next: null, total: 1 }
        : { items: [], has_more: false, next: null, total: 0 },
    );
    mountSearch();
    expect(document.body.textContent).not.toContain('Matrix — la série');
    expect(api.toutvTitles).not.toHaveBeenCalled();
  });

  it('filters TOU.TV by the submitted query and hides non-matching titles', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    vi.spyOn(api, 'toutvTitles').mockImplementation(async (kind) =>
      kind === 'film'
        ? { items: [title('Matrix — le film', 1), title('Unrelated Film', null)], has_more: false, next: null, total: 2 }
        : { items: [title('Matrix — la série', null)], has_more: false, next: null, total: 1 },
    );
    mountSearch();
    await submit('matrix');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Matrix'));
    expect(document.body.textContent).toContain('Matrix — la série');
    expect(document.body.textContent).not.toContain('Unrelated Film');
    // the TOU.TV film already matched by TMDB (tmdb_id 1) is deduped, not shown twice
    expect(document.body.textContent).not.toContain('Matrix — le film');
  });

  it('shows matching TOU.TV titles when the TMDB search fails', async () => {
    vi.spyOn(api, 'search').mockRejectedValue(new Error('tmdb down'));
    vi.spyOn(api, 'toutvTitles').mockImplementation(async (kind) =>
      kind === 'serie'
        ? { items: [title('Matrix — la série')], has_more: false, next: null, total: 1 }
        : { items: [], has_more: false, next: null, total: 0 },
    );
    mountSearch();
    await submit('matrix');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Matrix — la série'));
    expect(document.body.textContent).toContain('tmdb down');
  });

  it('shows TMDB results and "TOU.TV unavailable" when the catalogue fails', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    vi.spyOn(api, 'toutvTitles').mockRejectedValue(new Error('scrape failed'));
    mountSearch();
    await submit('matrix');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Matrix'));
    expect(document.body.textContent).toContain('TOU.TV unavailable');
  });

  it('shows "TOU.TV unavailable" with a Retry when the catalogue times out (empty error), never offline', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    const toutv = vi.spyOn(api, 'toutvTitles').mockRejectedValue(new ApiError(0, 'server_unreachable', 'timed out'));
    mountSearch();
    await submit('matrix');
    await vi.waitFor(() => expect(document.body.textContent).toContain('TOU.TV unavailable'));
    expect(document.body.textContent).toContain('Retry');
    expect(document.body.textContent).not.toContain('offline');

    const retry = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'Retry')!;
    retry.click();
    // two drains (film + serie) on the first search, two more on retry
    await vi.waitFor(() => expect(toutv).toHaveBeenCalledTimes(4));
  });

  it('clears the chip selection when the service leaves the next results', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix', ['Netflix'])], has_more: false, next: null, total: 1 });
    mountSearch();
    await submit('matrix');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Matrix'));
    const netflix = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'Netflix')!;
    expect(netflix).toBeDefined();
    netflix.click();
    flushSync();
    // new search without Netflix
    vi.mocked(api.search).mockResolvedValue({ items: [hit(2, 'Dune', ['Crave'])], has_more: false, next: null, total: 1 });
    await submit('dune');
    await vi.waitFor(() => expect(document.body.textContent).toContain('Dune'));
    // the Netflix chip is gone and Dune is visible (selection was cleared, not left filtering to nothing)
    expect([...document.body.querySelectorAll('button')].some((b) => b.textContent === 'Netflix')).toBe(false);
    expect(document.body.textContent).toContain('Dune');
  });

  it('a newer search replaces the TOU.TV matches of an older one', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'A')], has_more: false, next: null, total: 1 });
    vi.spyOn(api, 'toutvTitles').mockImplementation(async (kind) =>
      kind === 'serie'
        ? { items: [title('A-series'), title('B-series')], has_more: false, next: null, total: 2 }
        : { items: [], has_more: false, next: null, total: 0 },
    );
    mountSearch();
    await submit('a');
    await vi.waitFor(() => expect(document.body.textContent).toContain('A-series'));
    await submit('b');
    await vi.waitFor(() => expect(document.body.textContent).not.toContain('A-series'));
    expect(document.body.textContent).toContain('B-series');
  });
});

describe('recent searches', () => {
  it('re-runs a tapped recent search', async () => {
    const search = vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    recentSearches.add('matrix', 'all');
    mountSearch();
    expect(document.body.textContent).toContain('Recent searches');
    const matrix = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'matrix')!;
    matrix.click();
    await vi.waitFor(() => expect(search).toHaveBeenCalledWith('matrix'));
  });

  it('dismiss and clear do not run a search', async () => {
    const search = vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    recentSearches.add('matrix', 'all');
    recentSearches.add('dune', 'lookup');
    mountSearch();
    const dismiss = document.body.querySelector<HTMLButtonElement>('button[aria-label="Dismiss"]')!;
    dismiss.click();
    flushSync();
    expect(search).not.toHaveBeenCalled();
    const clear = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'Clear')!;
    clear.click();
    flushSync();
    expect(search).not.toHaveBeenCalled();
  });

  it('switches to the recorded segment when re-running a search made in TMDB', async () => {
    vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(1, 'Matrix')], has_more: false, next: null, total: 1 });
    const switchSegment = vi.fn();
    recentSearches.add('matrix', 'lookup');
    mountSearch({ switchSegment });
    const matrix = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'matrix')!;
    matrix.click();
    await vi.waitFor(() => expect(switchSegment).toHaveBeenCalledWith('lookup'));
  });
});
