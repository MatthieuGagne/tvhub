import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type SearchHit } from './api';
import { EMPTY_QUERY_ERROR, FilmSearch, filmByTmdb } from './films.svelte';

const hit = (tmdb_id: number, title: string) => ({ tmdb_id, title, year: 2000, justwatch_id: null }) as unknown as SearchHit;

afterEach(() => vi.restoreAllMocks());

describe('FilmSearch', () => {
  it('rejects a blank query without calling the API', async () => {
    const search = vi.spyOn(api, 'search');
    const s = new FilmSearch();
    s.query = '   ';
    expect(await s.submit()).toBe(false);
    expect(s.queryError).toBe(EMPTY_QUERY_ERROR);
    expect(search).not.toHaveBeenCalled();
  });

  it('searches the trimmed query and pages with its cursor', async () => {
    const search = vi
      .spyOn(api, 'search')
      .mockResolvedValueOnce({ items: [hit(1, 'A')], has_more: true, next: 'C1', total: null })
      .mockResolvedValueOnce({ items: [hit(2, 'B')], has_more: false, next: null, total: null });
    const s = new FilmSearch();
    s.query = ' dune ';
    expect(await s.submit()).toBe(true);
    expect(s.resultsQuery).toBe('dune');
    s.query = 'something else';
    await s.loadMore();
    expect(search).toHaveBeenNthCalledWith(2, 'dune', 'C1');
    expect(s.results.items?.map((h) => h.tmdb_id)).toEqual([1, 2]);
    expect(s.results.hasMore).toBe(false);
  });

  it('keeps the previous results when a new search fails', async () => {
    vi.spyOn(api, 'search')
      .mockResolvedValueOnce({ items: [hit(1, 'A')], has_more: false, next: null, total: null })
      .mockRejectedValueOnce(new Error('boom'));
    const s = new FilmSearch();
    s.query = 'a';
    await s.submit();
    s.query = 'b';
    expect(await s.submit()).toBe(false);
    expect(s.error).toBeTruthy();
    expect(s.resultsQuery).toBe('a');
    expect(s.results.items?.map((h) => h.tmdb_id)).toEqual([1]);
  });

  it('records the submitted query even when the search fails, and clears it with clearQuery', async () => {
    vi.spyOn(api, 'search').mockRejectedValue(new Error('boom'));
    const s = new FilmSearch();
    s.query = 'matrix';
    await s.submit();
    expect(s.submittedQuery).toBe('matrix');
    s.clearQuery();
    expect(s.submittedQuery).toBe('');
  });

  it('round-trips the submitted query in a snapshot', async () => {
    const s = new FilmSearch();
    s.restore({ query: 'x', submittedQuery: 'x' });
    const copy = new FilmSearch();
    copy.restore(s.snapshot());
    expect(copy.submittedQuery).toBe('x');
  });

  it('round-trips a snapshot and resumes paging from it', async () => {
    const search = vi.spyOn(api, 'search').mockResolvedValue({ items: [hit(2, 'B')], has_more: false, next: null, total: null });
    const s = new FilmSearch();
    s.restore({ query: 'x', results: [hit(1, 'A')], resultsNext: 'C1', resultsHasMore: true, resultsQuery: 'x' });
    const copy = new FilmSearch();
    copy.restore(s.snapshot());
    await copy.loadMore();
    expect(search).toHaveBeenCalledWith('x', 'C1');
    expect(copy.results.items?.map((h) => h.tmdb_id)).toEqual([1, 2]);
  });
});

describe('filmByTmdb', () => {
  it('passes the TMDB ref and match hints', async () => {
    const film = vi.spyOn(api, 'film').mockResolvedValue({} as never);
    await filmByTmdb({ tmdb_id: 5, title: 'T', year: null, justwatch_id: null });
    expect(film).toHaveBeenCalledWith('tmdb:5', { title: 'T', year: null, justwatch_id: undefined });
  });

  it('rejects a hit without a TMDB id instead of requesting tmdb:null', async () => {
    const film = vi.spyOn(api, 'film');
    await expect(filmByTmdb({ tmdb_id: null, title: 'T', year: null })).rejects.toThrow('no TMDB id');
    expect(film).not.toHaveBeenCalled();
  });
});
