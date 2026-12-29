import { afterEach, describe, expect, it } from 'vitest';
import type { SearchHit } from './api';
import { filmOpenFromFilm, originLabel } from './filmOrigin';
import { emptyLookupSnapshot, lookup, type LookupSnapshot } from './lookupState.svelte';
import { createNav } from './nav';

const hit = {
  title: 'Arrival',
  year: 2016,
  poster_url: 'arrival.jpg',
  tmdb_id: 329865,
  justwatch_id: 'tm123',
  available: [],
  seen: false,
  rating: null,
  liked: false,
} as SearchHit;

afterEach(() => {
  lookup.restore(emptyLookupSnapshot());
});

describe('lookup state snapshots', () => {
  it('keeps the user query and origin across the film history step, never the film id', () => {
    lookup.restore({ ...emptyLookupSnapshot(), query: 'arrival', resultsQuery: 'arrival', results: [hit] });
    lookup.openFilm(filmOpenFromFilm({ id: 4, title: 'Arrival', year: 2016 } as never), { kind: 'playlist', name: 'À voir' });

    expect(lookup.search.query).toBe('arrival');
    const snapshot = lookup.snapshot();
    expect(snapshot.query).toBe('arrival');
    expect(snapshot.film?.origin).toEqual({ kind: 'playlist', name: 'À voir' });
    expect(originLabel(snapshot.film?.origin)).toBe('← À voir');

    lookup.restore(emptyLookupSnapshot());
    lookup.restore(snapshot);
    expect(lookup.search.query).toBe('arrival');
    expect(lookup.film?.preview.title).toBe('Arrival');
    expect(lookup.film?.origin).toEqual({ kind: 'playlist', name: 'À voir' });
    expect(lookup.film?.detail).toBeNull();
  });

  it('marks results stale when the query changes, and fresh after a matching search', () => {
    lookup.restore({ ...emptyLookupSnapshot(), query: 'arrival', resultsQuery: 'arrival', results: [hit] });
    expect(lookup.stale).toBe(false);

    lookup.search.query = 'arrival 2';
    expect(lookup.stale).toBe(true);

    lookup.search.resultsQuery = 'arrival 2';
    expect(lookup.stale).toBe(false);
  });

  it('marks the open film stale as soon as the query is edited', () => {
    lookup.restore(emptyLookupSnapshot());
    lookup.search.query = 'arrival';
    lookup.openFilm(filmOpenFromFilm({ id: 4, title: 'Arrival', year: 2016 } as never), { kind: 'diary' });
    expect(lookup.stale).toBe(false);

    lookup.search.query = 'dune';
    expect(lookup.stale).toBe(true);
  });
});

describe('film history step', () => {
  it('Back from a film restores the origin screen and its state', async () => {
    let screen: { view: string; playlist: number | null; lookup: LookupSnapshot } = {
      view: 'playlists',
      playlist: 4,
      lookup: lookup.snapshot(),
    };
    const nav = createNav({
      root: screen,
      onRestore: (s) => {
        screen = s;
        lookup.restore(s.lookup);
      },
      storage: null,
    });
    try {
      lookup.restore({ ...emptyLookupSnapshot(), query: 'arrival', resultsQuery: 'arrival', results: [hit] });
      const listScreen = { view: 'playlists', playlist: 4, lookup: lookup.snapshot() };
      await nav.push(listScreen);
      nav.saveScroll();

      const open = filmOpenFromFilm({ id: 4, title: 'Arrival', year: 2016 } as never);
      lookup.openFilm(open, { kind: 'playlist', name: 'À voir' });
      await nav.push({ view: 'lookup', playlist: null, lookup: lookup.snapshot() });

      expect(lookup.search.query).toBe('arrival');
      expect(originLabel(lookup.film?.origin)).toBe('← À voir');

      const popped = new Promise<void>((resolve) => window.addEventListener('popstate', () => resolve(), { once: true }));
      history.back();
      await popped;
      await nav.idle();

      expect(screen.view).toBe('playlists');
      expect(screen.playlist).toBe(4);
      expect(lookup.search.query).toBe('arrival');
      expect(lookup.film).toBeNull();
    } finally {
      nav.dispose();
      history.replaceState(null, '');
    }
  });
});
