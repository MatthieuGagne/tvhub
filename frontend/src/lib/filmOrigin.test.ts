import { describe, expect, it } from 'vitest';
import type { DiaryEntry, Film, RecommendationItem, SearchHit, Session, TouTvTitle } from './api';
import {
  filmOpenFromDiaryEntry,
  filmOpenFromFilm,
  filmOpenFromHit,
  filmOpenFromRecommendation,
  filmOpenFromSession,
  filmOpenFromToutv,
  isStale,
  originLabel,
  previewFromOpen,
} from './filmOrigin';

const hit = {
  title: 'Arrival',
  year: 2016,
  poster_url: 'arrival.jpg',
  tmdb_id: 329865,
  justwatch_id: 'tm123',
  available: ['Netflix'],
  seen: false,
  rating: null,
  liked: false,
} as SearchHit;

const film = {
  id: 4,
  letterboxd_slug: 'arrival',
  title: 'Arrival',
  year: 2016,
  poster_url: 'arrival.jpg',
  runtime: 116,
  director: 'Denis Villeneuve',
  tmdb_id: 329865,
} as Film;

describe('originLabel', () => {
  it('names an open playlist after the playlist', () => {
    expect(originLabel({ kind: 'playlist', name: 'À voir' })).toBe('← À voir');
  });

  it('falls back when the playlist has no name', () => {
    expect(originLabel({ kind: 'playlist', name: '   ' })).toBe('← Playlist');
  });

  it('labels a film opened from similar films with the parent title', () => {
    expect(originLabel({ kind: 'similar', name: 'Inland Empire' })).toBe('← Inland Empire');
    expect(originLabel({ kind: 'similar', name: '   ' })).toBe('← Film');
  });

  it('labels the built-in lists and result list', () => {
    expect(originLabel({ kind: 'diary' })).toBe('← Diary');
    expect(originLabel({ kind: 'recommended' })).toBe('← Recommended');
    expect(originLabel({ kind: 'results' })).toBe('← Results');
    expect(originLabel({ kind: 'nowplaying' })).toBe('← Now Playing');
  });

  it('has no label without an origin', () => {
    expect(originLabel(null)).toBeNull();
    expect(originLabel(undefined)).toBeNull();
  });
});

describe('isStale', () => {
  it('turns stale as soon as the query differs from the submitted one', () => {
    expect(isStale('arrival', 'arrival 2')).toBe(true);
    expect(isStale('arrival', '')).toBe(true);
    expect(isStale('', 'arrival')).toBe(true);
  });

  it('stays fresh for the same query, ignoring surrounding whitespace', () => {
    expect(isStale('arrival', 'arrival')).toBe(false);
    expect(isStale('arrival', '  arrival  ')).toBe(false);
    expect(isStale('', '')).toBe(false);
  });
});

describe('opening a film from a list', () => {
  it('keeps the list data so the film can render before the detail request', () => {
    const open = filmOpenFromFilm(film);
    expect(open).toMatchObject({
      filmId: 4,
      tmdbId: 329865,
      title: 'Arrival',
      year: 2016,
      poster_url: 'arrival.jpg',
      director: 'Denis Villeneuve',
      runtime: 116,
    });
    expect(previewFromOpen(open)).toEqual({
      id: 4,
      title: 'Arrival',
      year: 2016,
      poster_url: 'arrival.jpg',
      director: 'Denis Villeneuve',
      runtime: 116,
      tmdb_id: 329865,
    });
  });

  it('opens a search hit by TMDB id, since it has no stored film id yet', () => {
    const open = filmOpenFromHit(hit);
    expect(open.filmId).toBeNull();
    expect(open.tmdbId).toBe(329865);
    expect(open.justwatchId).toBe('tm123');
    expect(previewFromOpen(open).title).toBe('Arrival');
  });

  it('opens diary entries, recommendations and sessions by film id', () => {
    const entry = { film_id: 7, title: 'Heat', year: 1995, poster_url: null } as DiaryEntry;
    expect(filmOpenFromDiaryEntry(entry)).toMatchObject({ filmId: 7, title: 'Heat', year: 1995 });
    const item = { film_id: 8, title: 'Alien', year: 1979, poster_url: 'alien.jpg' } as RecommendationItem;
    expect(filmOpenFromRecommendation(item)).toMatchObject({ filmId: 8, title: 'Alien', poster_url: 'alien.jpg' });
    const session = {
      film_id: 9,
      title: 'Dune',
      year: 2021,
      poster_url: null,
      runtime: 155,
    } as Session;
    expect(filmOpenFromSession(session)).toMatchObject({ filmId: 9, title: 'Dune', runtime: 155 });
  });
});

describe('filmOpenFromToutv', () => {
  it('maps a matched title to a TMDB film open', () => {
    const title: TouTvTitle = {
      kind: 'film', slug: 'tootsie', key: '1', title: 'Tootsie', info: 'Drame | 117 min',
      tier: 'Member', image_url: '', tmdb_id: 10661, year: 1982, poster_url: 'p.jpg',
    };
    expect(filmOpenFromToutv(title)).toEqual({
      filmId: null, tmdbId: 10661, justwatchId: null, title: 'Tootsie', year: 1982,
      poster_url: 'p.jpg', director: null, runtime: null,
    });
  });

  it('labels the toutv origin', () => {
    expect(originLabel({ kind: 'toutv' })).toBe('← TOU.TV');
  });
});
