import { api, describe, type FilmDetail, type SearchHit, type Session } from './api';
import type { PanelKind } from './filmCard';
import {
  isStale,
  previewFromOpen,
  type FilmOpen,
  type FilmOrigin,
  type FilmPreview,
} from './filmOrigin';

export type LookupFilm = {
  key: string;
  open: FilmOpen;
  preview: FilmPreview;
  detail: FilmDetail | null;
  origin: FilmOrigin | null;
  /** The query in the search box when the film was opened; editing the box makes the film stale. */
  queryAtOpen: string;
  loading: boolean;
};

export type LookupSnapshot = {
  query: string;
  results: SearchHit[] | null;
  resultsNext: string | null;
  resultsHasMore: boolean;
  resultsQuery: string;
  film: {
    open: FilmOpen;
    preview: FilmPreview;
    detail: FilmDetail | null;
    origin: FilmOrigin | null;
    queryAtOpen: string;
  } | null;
};

export function emptyLookupSnapshot(): LookupSnapshot {
  return { query: '', results: null, resultsNext: null, resultsHasMore: false, resultsQuery: '', film: null };
}

let seq = 0;

class LookupStore {
  /** The user's own search text; never replaced by a film id. */
  query = $state('');
  results = $state<SearchHit[] | null>(null);
  resultsNext = $state<string | null>(null);
  resultsHasMore = $state(false);
  /** The query the current results came from. */
  resultsQuery = $state('');
  film = $state<LookupFilm | null>(null);
  current = $state<Session | null>(null);
  logging = $state<Session | null>(null);
  busy = $state(false);
  error = $state<string | null>(null);
  hitPanel = $state<{ tmdbId: number | null; filmId: number; kind: PanelKind } | null>(null);

  /** True as soon as the search box differs from the query the visible results/film belong to. */
  stale = $derived(
    this.film !== null
      ? isStale(this.film.queryAtOpen, this.query)
      : this.results !== null && isStale(this.resultsQuery, this.query),
  );

  snapshot(): LookupSnapshot {
    const film = this.film;
    return {
      query: this.query,
      results: $state.snapshot(this.results) as SearchHit[] | null,
      resultsNext: this.resultsNext,
      resultsHasMore: this.resultsHasMore,
      resultsQuery: this.resultsQuery,
      film: film
        ? {
            open: $state.snapshot(film.open) as FilmOpen,
            preview: $state.snapshot(film.preview) as FilmPreview,
            detail: $state.snapshot(film.detail) as FilmDetail | null,
            origin: $state.snapshot(film.origin) as FilmOrigin | null,
            queryAtOpen: film.queryAtOpen,
          }
        : null,
    };
  }

  restore(snapshot: LookupSnapshot | null | undefined) {
    const snap = snapshot ?? emptyLookupSnapshot();
    this.query = typeof snap.query === 'string' ? snap.query : '';
    this.results = snap.results ?? null;
    this.resultsNext = typeof snap.resultsNext === 'string' ? snap.resultsNext : null;
    this.resultsHasMore = snap.resultsHasMore === true;
    this.resultsQuery = typeof snap.resultsQuery === 'string' ? snap.resultsQuery : '';
    this.film = snap.film
      ? {
          key: `restored-${++seq}`,
          open: snap.film.open,
          preview: snap.film.preview,
          detail: snap.film.detail,
          origin: snap.film.origin,
          queryAtOpen: snap.film.queryAtOpen ?? this.query,
          loading: false,
        }
      : null;
    this.error = null;
    this.busy = false;
    this.hitPanel = null;
  }

  async loadMoreResults() {
    if (this.results === null || !this.resultsHasMore || this.busy) return;
    this.busy = true;
    this.error = null;
    try {
      const page = await api.search(this.resultsQuery, this.resultsNext);
      this.results = [...this.results, ...page.items];
      this.resultsNext = page.next;
      this.resultsHasMore = page.has_more;
    } catch (e) {
      this.error = describe(e);
    } finally {
      this.busy = false;
    }
  }

  /** Shows the film immediately from `open`; the caller refreshes its detail in the background. */
  openFilm(open: FilmOpen, origin: FilmOrigin | null): string {
    const key = `film-${++seq}`;
    this.film = {
      key,
      open,
      preview: previewFromOpen(open),
      detail: null,
      origin,
      queryAtOpen: this.query,
      loading: true,
    };
    this.error = null;
    this.hitPanel = null;
    return key;
  }

  /** Fetches the full detail for the film opened under `key`; ignores responses if the film changed meanwhile. */
  async refreshFilm(key: string) {
    const current = this.film;
    if (!current || current.key !== key) return;
    const { open } = current;
    try {
      const detail =
        open.filmId !== null
          ? await api.filmById(open.filmId)
          : open.tmdbId !== null
            ? await api.film(`tmdb:${open.tmdbId}`, {
                title: open.title,
                year: open.year,
                justwatch_id: open.justwatchId ?? undefined,
              })
            : null;
      if (this.film?.key !== key) return;
      this.film = { ...current, detail, loading: false };
    } catch (e) {
      if (this.film?.key !== key) return;
      this.film = { ...current, loading: false };
      this.error = describe(e);
    }
  }
}

export const lookup = new LookupStore();
