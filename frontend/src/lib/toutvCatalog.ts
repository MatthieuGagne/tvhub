import type { TouTvTitle } from './api';
import { toutvFilmList, toutvSerieList } from './listCache.svelte';
import type { PagedList } from './pagedList.svelte';

async function drain(list: PagedList<TouTvTitle>): Promise<void> {
  if (list.items === null) await list.loadInitial();
  // `!list.loadingMore` avoids a busy-spin while an external loadMore (the TOU.TV tab's sentinel) is in flight.
  while (list.hasMore && !list.loadingMore) {
    await list.loadMore();
    if (list.error !== null) return; // a page failed; the next call retries from loadMore
  }
}

/** Loads every TOU.TV film and series page so "All" can filter the full catalogue (lazy, cached).
 *  Single-flight: concurrent searches share one drain; it is cleared when it settles so a failure
 *  (or a refresh that reset the lists) can be retried. */
let inFlight: Promise<void> | null = null;
export function loadToutvCatalog(): Promise<void> {
  inFlight ??= Promise.all([drain(toutvFilmList), drain(toutvSerieList)])
    .then(() => undefined)
    .finally(() => {
      inFlight = null;
    });
  return inFlight;
}
