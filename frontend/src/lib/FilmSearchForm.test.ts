import { createRawSnippet, flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type SearchHit } from './api';
import { FilmSearch } from './films.svelte';
import FilmSearchForm from './FilmSearchForm.svelte';

const hit = (tmdb_id: number, title: string) => ({ tmdb_id, title }) as SearchHit;

const actionsSnippet = createRawSnippet(() => ({ render: () => '<button type="button" class="find">Find</button>' }));
const hitSnippet = createRawSnippet<[SearchHit]>((getHit) => ({ render: () => `<span class="hit">${getHit().title}</span>` }));

let destroy: (() => void) | null = null;

function render(search: FilmSearch, props: Record<string, unknown> = {}) {
  const component = mount(FilmSearchForm, {
    target: document.body,
    props: {
      search,
      placeholder: 'Search films by title',
      onsubmit: () => {},
      actions: actionsSnippet,
      hit: hitSnippet,
      ...props,
    },
  });
  destroy = () => unmount(component);
  flushSync();
  return component;
}

afterEach(() => {
  destroy?.();
  destroy = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('FilmSearchForm', () => {
  it('binds the input to the query and clears queryError as you type', () => {
    const search = new FilmSearch();
    search.queryError = 'Enter a film title to search.';
    render(search);
    const input = document.body.querySelector('input')!;
    expect(input.value).toBe('');

    search.query = 'dune';
    flushSync();
    expect(input.value).toBe('dune');

    input.value = 'd';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    expect(search.query).toBe('d');
    expect(search.queryError).toBeNull();
  });

  it('shows the clear button only with a query and clears both query and queryError', () => {
    const search = new FilmSearch();
    render(search);
    expect(document.body.querySelector('.clear')).toBeNull();

    search.query = 'dune';
    search.queryError = 'oops';
    flushSync();
    const clear = document.body.querySelector<HTMLButtonElement>('.clear');
    expect(clear).not.toBeNull();
    clear!.click();
    flushSync();
    expect(search.query).toBe('');
    expect(search.queryError).toBeNull();
    expect(document.body.querySelector('.clear')).toBeNull();
  });

  it('renders the queryError and search error messages', async () => {
    vi.spyOn(api, 'search').mockRejectedValue(new Error('backend down'));
    const search = new FilmSearch();
    render(search);

    search.queryError = 'Enter a film title to search.';
    flushSync();
    expect(document.body.textContent).toContain('Enter a film title to search.');

    search.queryError = null;
    search.query = 'dune';
    await search.submit();
    flushSync();
    expect(search.error).toBeTruthy();
    expect(document.body.textContent).toContain('backend down');
  });

  it('shows "No films found" for an empty result list', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [], resultsHasMore: false, resultsQuery: 'dune' });
    render(search);
    expect(document.body.textContent).toContain('No films found');
    expect(document.body.querySelector('.list')).toBeNull();
  });

  it('wraps the empty state in a card when the form is a card (Lookup)', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [], resultsHasMore: false, resultsQuery: 'dune' });
    render(search);
    const empty = [...document.body.querySelectorAll('p.muted')].find((p) => p.textContent === 'No films found');
    expect(empty).toBeDefined();
    expect(empty!.parentElement?.classList.contains('card')).toBe(true);
  });

  it('leaves the empty state as a bare paragraph in a nested form (Now Playing)', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [], resultsHasMore: false, resultsQuery: 'dune' });
    render(search, { formClass: 'find-form' });
    const empty = [...document.body.querySelectorAll('p.muted')].find((p) => p.textContent === 'No films found');
    expect(empty).toBeDefined();
    expect(empty!.closest('.card')).toBeNull();
  });

  it('renders each result through the hit snippet', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [hit(1, 'Dune'), hit(2, 'Dune Part Two')], resultsHasMore: false, resultsQuery: 'dune' });
    render(search);
    const hits = [...document.body.querySelectorAll('.hit')];
    expect(hits.map((h) => h.textContent)).toEqual(['Dune', 'Dune Part Two']);
  });

  it('renders the loading snippet while searching with no results yet', () => {
    const loadingSnippet = createRawSnippet(() => ({ render: () => '<div class="loading">Loading…</div>' }));
    const search = new FilmSearch();
    render(search, { loading: loadingSnippet });
    search.searching = true;
    flushSync();
    expect(document.body.querySelector('.loading')).not.toBeNull();
    expect(document.body.textContent).toContain('Loading…');
  });

  it('renders the more snippet after results when provided', () => {
    const moreSnippet = createRawSnippet(() => ({ render: () => '<button type="button">More results</button>' }));
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [hit(1, 'Dune')], resultsHasMore: true, resultsQuery: 'dune' });
    render(search, { more: moreSnippet });
    expect(document.body.textContent).toContain('More results');
  });

  it('suppresses the results, empty and loading region when hideResults is set', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [hit(1, 'Dune')], resultsHasMore: false, resultsQuery: 'dune' });
    render(search, { hideResults: true });
    expect(document.body.querySelector('.hit')).toBeNull();
    expect(document.body.textContent).not.toContain('No films found');
  });

  it('applies the stale class to the results list', () => {
    const search = new FilmSearch();
    search.restore({ query: 'dune', results: [hit(1, 'Dune')], resultsHasMore: false, resultsQuery: 'dune' });
    render(search, { stale: true });
    expect(document.body.querySelector('.list.stale')).not.toBeNull();
  });

  it('calls onsubmit when the form is submitted', () => {
    const onsubmit = vi.fn();
    const search = new FilmSearch();
    render(search, { onsubmit });
    document.body.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    expect(onsubmit).toHaveBeenCalled();
  });
});
