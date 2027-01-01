import type { TouTvTitle } from './api';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
import type { PagedList } from './pagedList.svelte';

async function drain(list: PagedList<TouTvTitle>): Promise<void> {
  if (list.items === null) await list.loadInitial();
  while (list.hasMore) {
    await list.loadMore();
    if (list.error !== null) return; // a page failed; the next call retries from loadMore
  }
}

/** Loads every TOU.TV film and series page so "All" can filter the full catalogue (lazy, cached). */
export function loadToutvCatalog(): Promise<void> {
  return Promise.all([drain(toutvFilmList), drain(toutvSerieList)]).then(() => undefined);
}
