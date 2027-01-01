import { api, describe, type FilmDetail, type SearchHit } from './api';
import { createPagedList, type PagedList } from './pagedList.svelte';

export const EMPTY_QUERY_ERROR = 'Enter a film title to search.';

/** A film known by its TMDB id; title and year let the backend match it before it is in the database. */
type TmdbFilm = { tmdb_id: number | null; title: string; year: number | null; justwatch_id?: string | null };

/** Fetches (and if needed creates) the film behind a TMDB search hit; rejects hits without a TMDB id. */
export async function filmByTmdb(film: TmdbFilm): Promise<FilmDetail> {
  if (film.tmdb_id === null) throw new Error(`${film.title} has no TMDB id, so it cannot be opened.`);
  return api.film(`tmdb:${film.tmdb_id}`, {
    title: film.title,
    year: film.year,
    justwatch_id: film.justwatch_id ?? undefined,
  });
}

export type FilmSearchSnapshot = {
  query: string;
  results: SearchHit[] | null;
  resultsNext: string | null;
  resultsHasMore: boolean;
  resultsQuery: string;
  /** The query of the last submit attempt, even when that search failed; empty before any search. */
  submittedQuery: string;
};

export function emptyFilmSearchSnapshot(): FilmSearchSnapshot {
  return { query: '', results: null, resultsNext: null, resultsHasMore: false, resultsQuery: '', submittedQuery: '' };
}

function pagedSearch(q: string, initial: Parameters<typeof createPagedList<SearchHit>>[1] = null) {
  return createPagedList<SearchHit>((next) => api.search(q, next), initial);
}

/** A film search box: the query, its validation, and the paged results of the last successful search. */
export class FilmSearch {
  /** The user's own search text. */
  query = $state('');
  queryError = $state<string | null>(null);
  /** The query the current results came from. */
  resultsQuery = $state('');
  /** The query of the last submit attempt, even when that search failed; empty before any search or after clear. */
  submittedQuery = $state('');
  /** True while a new search's first page is loading; the previous results stay visible meanwhile. */
  searching = $state(false);
  #error = $state<string | null>(null);
  #results = $state.raw<PagedList<SearchHit>>(pagedSearch(''));
  #generation = 0;

  get results(): PagedList<SearchHit> {
    return this.#results;
  }

  get error(): string | null {
    return this.#error ?? this.#results.error;
  }

  /**
   * Runs a new search for the trimmed query, dismissing the on-screen keyboard.
   * Resolves true when its results replaced the previous ones.
   */
  async submit(): Promise<boolean> {
    const q = this.query.trim();
    if (!q) {
      this.queryError = EMPTY_QUERY_ERROR;
      return false;
    }
    (document.activeElement as HTMLElement | null)?.blur();
    const gen = ++this.#generation;
    this.queryError = null;
    this.#error = null;
    this.searching = true;
    this.submittedQuery = q;
    try {
      const page = await api.search(q);
      if (gen !== this.#generation) return false;
      this.#results = pagedSearch(q, { items: page.items, next: page.next, hasMore: page.has_more, total: page.total });
      this.resultsQuery = q;
      return true;
    } catch (e) {
      if (gen === this.#generation) this.#error = describe(e);
      return false;
    } finally {
      if (gen === this.#generation) this.searching = false;
    }
  }

  loadMore(): Promise<void> {
    this.#error = null;
    return this.#results.loadMore();
  }

  clearQuery() {
    this.query = '';
    this.queryError = null;
    this.submittedQuery = '';
  }

  snapshot(): FilmSearchSnapshot {
    return {
      query: this.query,
      results: $state.snapshot(this.#results.items) as SearchHit[] | null,
      resultsNext: this.#results.next,
      resultsHasMore: this.#results.hasMore,
      resultsQuery: this.resultsQuery,
      submittedQuery: this.submittedQuery,
    };
  }

  /** Replaces the whole state; an in-flight search is discarded. Tolerates snapshots saved by older versions. */
  restore(snap: Partial<FilmSearchSnapshot> | null | undefined) {
    this.#generation += 1;
    this.query = typeof snap?.query === 'string' ? snap.query : '';
    this.resultsQuery = typeof snap?.resultsQuery === 'string' ? snap.resultsQuery : '';
    this.submittedQuery = typeof snap?.submittedQuery === 'string' ? snap.submittedQuery : '';
    this.#results = pagedSearch(
      this.resultsQuery,
      snap?.results
        ? {
            items: snap.results,
            next: typeof snap.resultsNext === 'string' ? snap.resultsNext : null,
            hasMore: snap.resultsHasMore === true,
            total: null,
          }
        : null,
    );
    this.queryError = null;
    this.#error = null;
    this.searching = false;
  }
}
