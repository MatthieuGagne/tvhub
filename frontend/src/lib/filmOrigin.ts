import type { DiaryEntry, Film, RecommendationItem, SearchHit, Session, SimilarFilm, TouTvTitle } from './api';

/** Where a film detail was opened from, stored in the history entry so Back is labelled by it. */
export type FilmOrigin =
  | { kind: 'playlist'; name: string }
  | { kind: 'diary' }
  | { kind: 'recommended' }
  | { kind: 'results' }
  | { kind: 'nowplaying' }
  | { kind: 'toutv' }
  | { kind: 'similar'; name: string };

const ORIGIN_LABEL: Record<
  Exclude<FilmOrigin, { kind: 'playlist' } | { kind: 'similar' }>['kind'],
  string
> = {
  diary: 'Diary',
  recommended: 'Recommended',
  results: 'Results',
  nowplaying: 'Now Playing',
  toutv: 'TOU.TV',
};

/** The Back button text for a film opened from `origin`; null when there is nowhere to go back to. */
export function originLabel(origin: FilmOrigin | null | undefined): string | null {
  if (!origin) return null;
  if (origin.kind === 'playlist') return `← ${origin.name.trim() || 'Playlist'}`;
  if (origin.kind === 'similar') return `← ${origin.name.trim() || 'Film'}`;
  return `← ${ORIGIN_LABEL[origin.kind]}`;
}

/** What the caller already knows about a film, enough to render it before the detail request finishes. */
export type FilmOpen = {
  filmId: number | null;
  tmdbId: number | null;
  justwatchId: string | null;
  title: string;
  year: number | null;
  poster_url: string | null;
  director: string | null;
  runtime: number | null;
};

/** The subset of film data available before the full detail loads. */
export type FilmPreview = {
  id: number | null;
  title: string;
  year: number | null;
  poster_url: string | null;
  director: string | null;
  runtime: number | null;
  tmdb_id: number | null;
};

export function previewFromOpen(open: FilmOpen): FilmPreview {
  return {
    id: open.filmId,
    title: open.title,
    year: open.year,
    poster_url: open.poster_url,
    director: open.director,
    runtime: open.runtime,
    tmdb_id: open.tmdbId,
  };
}

export function filmOpenFromFilm(film: Film): FilmOpen {
  return {
    filmId: film.id,
    tmdbId: film.tmdb_id,
    justwatchId: null,
    title: film.title,
    year: film.year,
    poster_url: film.poster_url,
    director: film.director,
    runtime: film.runtime,
  };
}

export function filmOpenFromDiaryEntry(entry: DiaryEntry): FilmOpen {
  return {
    filmId: entry.film_id,
    tmdbId: null,
    justwatchId: null,
    title: entry.title,
    year: entry.year,
    poster_url: entry.poster_url,
    director: null,
    runtime: null,
  };
}

export function filmOpenFromRecommendation(item: RecommendationItem): FilmOpen {
  return {
    filmId: item.film_id,
    tmdbId: null,
    justwatchId: null,
    title: item.title,
    year: item.year,
    poster_url: item.poster_url,
    director: null,
    runtime: null,
  };
}

export function filmOpenFromSimilar(
  film: Pick<SimilarFilm, 'film_id' | 'tmdb_id' | 'title' | 'year' | 'poster_url'>,
): FilmOpen {
  return {
    filmId: film.film_id,
    tmdbId: film.tmdb_id,
    justwatchId: null,
    title: film.title,
    year: film.year,
    poster_url: film.poster_url,
    director: null,
    runtime: null,
  };
}

export function filmOpenFromHit(hit: SearchHit): FilmOpen {
  return {
    filmId: null,
    tmdbId: hit.tmdb_id,
    justwatchId: hit.justwatch_id,
    title: hit.title,
    year: hit.year,
    poster_url: hit.poster_url,
    director: null,
    runtime: null,
  };
}

export function filmOpenFromSession(session: Session): FilmOpen {
  return {
    filmId: session.film_id,
    tmdbId: null,
    justwatchId: null,
    title: session.title,
    year: session.year,
    poster_url: session.poster_url,
    director: null,
    runtime: session.runtime,
  };
}

export function filmOpenFromToutv(title: TouTvTitle): FilmOpen {
  return {
    filmId: null,
    tmdbId: title.tmdb_id,
    justwatchId: null,
    title: title.title,
    year: title.year,
    poster_url: title.poster_url,
    director: null,
    runtime: null,
  };
}

/** Results or film belong to an older query as soon as the search box differs from the submitted/opened query. */
export function isStale(queryAtSubmit: string, query: string): boolean {
  return query.trim() !== queryAtSubmit.trim();
}
