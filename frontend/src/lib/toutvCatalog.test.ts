import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type TouTvTitle } from './api';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
import { loadToutvCatalog } from './toutvCatalog';

const t = (n: string, tmdbId: number | null = null): TouTvTitle => ({ title: n, tmdb_id: tmdbId } as TouTvTitle);

afterEach(() => {
  toutvFilmList.reset();
  toutvSerieList.reset();
  vi.restoreAllMocks();
});

describe('loadToutvCatalog', () => {
  it('drains films and series to the last page', async () => {
    let filmCalls = 0;
    const films = vi.spyOn(api, 'toutvTitles').mockImplementation(async (kind) => {
      if (kind === 'film') {
        filmCalls += 1;
        return filmCalls === 1
          ? { items: [t('F1'), t('F2')], has_more: true, next: '2', total: 3 }
          : { items: [t('F3')], has_more: false, next: null, total: 3 };
      }
      return { items: [t('S1')], has_more: false, next: null, total: 1 };
    });

    await loadToutvCatalog();

    // film: page 1 (has_more) then page 2; serie: page 1
    expect(films).toHaveBeenCalledTimes(3);
    expect(toutvFilmList.items?.map((x) => x.title)).toEqual(['F1', 'F2', 'F3']);
    expect(toutvSerieList.items?.map((x) => x.title)).toEqual(['S1']);
  });

  it('loads both lists from nothing (first search with nothing loaded)', async () => {
    const films = vi.spyOn(api, 'toutvTitles').mockResolvedValue({ items: [t('F1')], has_more: false, next: null, total: 1 });
    await loadToutvCatalog();
    expect(films).toHaveBeenCalledWith('film', null);
    expect(films).toHaveBeenCalledWith('serie', null);
  });
});
