import { lookup } from './lookupState.svelte';
import { recentSearches } from './recentSearches.svelte';

/** Runs the search for the current query, records it, and clears any open film before the nav is persisted. */
export async function runSearch(segment: 'all' | 'lookup', onupdate: () => void): Promise<boolean> {
  lookup.error = null;
  const ok = await lookup.search.submit();
  if (ok) {
    recentSearches.add(lookup.search.resultsQuery, segment);
    lookup.film = null;
    lookup.hitPanel = null;
  }
  onupdate();
  return ok;
}
