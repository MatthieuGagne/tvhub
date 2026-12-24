import { describe, expect, it } from 'vitest';
import type { FilmDetails } from './api';
import { countryNames, ratings } from './filmDetails';

const none: FilmDetails = {
  overview: null,
  cast: [],
  trailer_key: null,
  french_title: null,
  genres: [],
  countries: [],
  imdb_score: null,
  imdb_votes: null,
  tmdb_score: null,
  jw_score: null,
};

describe('ratings', () => {
  it('formats every score the film has', () => {
    expect(ratings({ ...none, imdb_score: 8.8, imdb_votes: 2899103, tmdb_score: 8.373, jw_score: 0.9705 })).toEqual([
      'IMDb 8.8 (2.9M)',
      'TMDB 8.4',
      'JustWatch 97%',
    ]);
  });
  it('hides missing and zero scores, and votes when absent', () => {
    expect(ratings(none)).toEqual([]);
    expect(ratings({ ...none, imdb_score: 6, tmdb_score: 0 })).toEqual(['IMDb 6.0']);
    expect(ratings({ ...none, imdb_score: 7.1, imdb_votes: 4200 })).toEqual(['IMDb 7.1 (4k)']);
  });
});

describe('countryNames', () => {
  it('names ISO codes in English', () => {
    expect(countryNames(['US', 'FR'])).toEqual(['United States', 'France']);
  });
});
