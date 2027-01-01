import { lookup } from './lookupState.svelte';
import { recentSearches } from './recentSearches.svelte';
import { loadToutvCatalog } from './toutvCatalog';

/** Runs a search for the current query in `segment`: TMDB always, TOU.TV only for "all". */
export async function runSearch(segment: 'all' | 'lookup', onupdate: () => void): Promise<boolean> {
  lookup.error = null;
  const tmdb = lookup.search.submit();
  const toutv = segment === 'all' ? loadToutvCatalog() : Promise.resolve();
  const ok = await tmdb;
  if (ok) recentSearches.add(lookup.search.resultsQuery, segment);
  await toutv;
  onupdate();
  return ok;
}
