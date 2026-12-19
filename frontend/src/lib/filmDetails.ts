import type { FilmDetails } from './api';

const regions = new Intl.DisplayNames(['en'], { type: 'region' });

export function countryNames(codes: string[]): string[] {
  return codes.map((code) => {
    try {
      return regions.of(code) ?? code;
    } catch {
      return code;
    }
  });
}

function compact(votes: number): string {
  if (votes >= 1_000_000) return `${(votes / 1_000_000).toFixed(1)}M`;
  if (votes >= 1_000) return `${Math.round(votes / 1_000)}k`;
  return String(votes);
}

/** One entry per score the film has (a 0 score means unrated): IMDb with votes, TMDB, JustWatch. */
export function ratings(d: FilmDetails): string[] {
  const out: string[] = [];
  if (d.imdb_score) out.push(`IMDb ${d.imdb_score.toFixed(1)}${d.imdb_votes ? ` (${compact(d.imdb_votes)})` : ''}`);
  if (d.tmdb_score) out.push(`TMDB ${d.tmdb_score.toFixed(1)}`);
  if (d.jw_score) out.push(`JustWatch ${Math.round(d.jw_score * 100)}%`);
  return out;
}

export const tmdbUrl = (tmdbId: number) => `https://www.themoviedb.org/movie/${tmdbId}`;

export const trailerEmbedUrl = (key: string) =>
  `https://www.youtube-nocookie.com/embed/${encodeURIComponent(key)}?autoplay=1&playsinline=1`;
