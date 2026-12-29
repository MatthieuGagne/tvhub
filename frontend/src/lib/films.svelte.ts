import { api, type FilmDetail, type SearchHit } from './api';
import { createPagedList, type PagedList } from './pagedList.svelte';

export const EMPTY_QUERY_ERROR = 'Enter a film title to search.';

/** A film known by its TMDB id; title and year let the backend match it before it is in the database. */
export type TmdbFilm = { tmdb_id: number | null; title: string; year: number | null; justwatch_id?: string | null };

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
};

function pagedSearch(q: string, initial?: Pick<FilmSearchSnapshot, 'results' | 'resultsNext' | 'resultsHasMore'>) {
  return createPagedList<SearchHit>(
    (next) => api.search(q, next),
    initial?.results ? { items: initial.results, next: initial.resultsNext, hasMore: initial.resultsHasMore, total: null } : null,
  );
}

/** A film search box: the query, its validation, and the paged results of the last successful search. */
export class FilmSearch {
  /** The user's own search text. */
  query = $state('');
  queryError = $state<string | null>(null);
  /** The query the current results came from. */
  resultsQuery = $state('');
  /** True while a new search's first page is loading; the previous results stay visible meanwhile. */
  searching = $state(false);
  #error = $state<string | null>(null);
  #results = $state<PagedList<SearchHit>>(pagedSearch(''));
  #generation = 0;

  get results(): PagedList<SearchHit> {
    return this.#results;
  }

  get error(): string | null {
    return this.#error ?? this.#results.error;
  }

  /** Runs a new search for the trimmed query. Resolves true when its results replaced the previous ones. */
  async submit(): Promise<boolean> {
    const q = this.query.trim();
    if (!q) {
      this.queryError = EMPTY_QUERY_ERROR;
      return false;
    }
    const gen = ++this.#generation;
    this.queryError = null;
    this.#error = null;
    this.searching = true;
    const list = pagedSearch(q);
    await list.loadInitial();
    if (gen !== this.#generation) return false;
    this.searching = false;
    if (list.error) {
      this.#error = list.error;
      return false;
    }
    this.#results = list;
    this.resultsQuery = q;
    return true;
  }

  loadMore(): Promise<void> {
    this.#error = null;
    return this.#results.loadMore();
  }

  clearQuery() {
    this.query = '';
    this.queryError = null;
  }

  snapshot(): FilmSearchSnapshot {
    return {
      query: this.query,
      results: $state.snapshot(this.#results.items) as SearchHit[] | null,
      resultsNext: this.#results.next,
      resultsHasMore: this.#results.hasMore,
      resultsQuery: this.resultsQuery,
    };
  }

  /** Replaces the whole state; an in-flight search is discarded. Tolerates snapshots saved by older versions. */
  restore(snap: Partial<FilmSearchSnapshot> | null | undefined) {
    this.#generation += 1;
    this.query = typeof snap?.query === 'string' ? snap.query : '';
    this.resultsQuery = typeof snap?.resultsQuery === 'string' ? snap.resultsQuery : '';
    this.#results = pagedSearch(this.resultsQuery, {
      results: snap?.results ?? null,
      resultsNext: typeof snap?.resultsNext === 'string' ? snap.resultsNext : null,
      resultsHasMore: snap?.resultsHasMore === true,
    });
    this.queryError = null;
    this.#error = null;
    this.searching = false;
  }
}
