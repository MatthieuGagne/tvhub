import { api, describe, type FilmDetail, type Session } from './api';
import type { PanelKind } from './filmCard';
import { FilmSearch, filmByTmdb, type FilmSearchSnapshot } from './films.svelte';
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

export type LookupSnapshot = FilmSearchSnapshot & {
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
  /** The search box; its query is the user's own text, never replaced by a film id. */
  readonly search = new FilmSearch();
  film = $state<LookupFilm | null>(null);
  current = $state<Session | null>(null);
  logging = $state<Session | null>(null);
  busy = $state(false);
  error = $state<string | null>(null);
  hitPanel = $state<{ tmdbId: number | null; filmId: number; kind: PanelKind } | null>(null);

  /** True as soon as the search box differs from the query the visible results/film belong to. */
  stale = $derived(
    this.film !== null
      ? isStale(this.film.queryAtOpen, this.search.query)
      : this.search.results.items !== null && isStale(this.search.resultsQuery, this.search.query),
  );

  snapshot(): LookupSnapshot {
    const film = this.film;
    return {
      ...this.search.snapshot(),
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
    this.search.restore(snap);
    this.film = snap.film
      ? {
          key: `restored-${++seq}`,
          open: snap.film.open,
          preview: snap.film.preview,
          detail: snap.film.detail,
          origin: snap.film.origin,
          queryAtOpen: snap.film.queryAtOpen ?? this.search.query,
          loading: false,
        }
      : null;
    this.error = null;
    this.busy = false;
    this.hitPanel = null;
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
      queryAtOpen: this.search.query,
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
            ? await filmByTmdb({
                tmdb_id: open.tmdbId,
                title: open.title,
                year: open.year,
                justwatch_id: open.justwatchId,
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
