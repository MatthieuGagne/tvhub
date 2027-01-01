import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { filmOpenFromFilm } from './filmOrigin';
import { playlistsCache } from './listCache.svelte';
import { emptyLookupSnapshot, lookup } from './lookupState.svelte';
import { Screens } from './screens.svelte';

let screens: Screens;

async function pressBack() {
  const popped = new Promise((resolve) => window.addEventListener('popstate', resolve, { once: true }));
  history.back();
  await popped;
  await screens.nav.idle();
}

const film = (id: number) => filmOpenFromFilm({ id, title: `Film ${id}`, year: 2000 } as never);

beforeEach(() => {
  history.replaceState(null, '');
  screens = new Screens({ storage: null });
});

afterEach(() => {
  screens.dispose();
  vi.restoreAllMocks();
  lookup.restore(emptyLookupSnapshot());
});

describe('screens', () => {
  it('puts every tab one step above the first screen', async () => {
    await screens.go('remote');
    await screens.go('diary');
    expect(screens.nav.depth()).toBe(1);
    await pressBack();
    expect(screens.view).toBe('all');
    expect(screens.nav.depth()).toBe(0);
  });

  it('returns to the top of the current tab when it is tapped again', async () => {
    await screens.go('playlists');
    screens.openPlaylist(3);
    await screens.nav.idle();
    expect(screens.nav.depth()).toBe(2);
    await screens.go('playlists');
    expect(screens.nav.depth()).toBe(1);
    expect(screens.playlist).toBeNull();
  });

  it('clears the list caches when changing tab', async () => {
    playlistsCache.items = [];
    await screens.go('recommended');
    expect(playlistsCache.items).toBeNull();
  });

  it('keeps the caches when the current tab is already at its top', async () => {
    await screens.go('recommended');
    playlistsCache.items = [];
    await screens.go('recommended');
    expect(playlistsCache.items).toEqual([]);
  });

  it('replaces the Search tab entry when switching its segments', async () => {
    // Search is the first screen ("all" at depth 0); switching its segments replaces in place.
    await screens.switchSegment('toutv');
    expect(screens.view).toBe('toutv');
    expect(screens.nav.depth()).toBe(0);
    await screens.switchSegment('lookup');
    expect(screens.view).toBe('lookup');
    expect(screens.nav.depth()).toBe(0);
  });

  it('opens the tab when switching segments below its entry or from another tab', async () => {
    await screens.go('playlists');
    screens.openPlaylist(3);
    await screens.nav.idle();
    await screens.switchSegment('diary');
    expect(screens.view).toBe('diary');
    expect(screens.nav.depth()).toBe(1);

    await screens.switchSegment('toutv');
    expect(screens.view).toBe('toutv');
    expect(screens.nav.depth()).toBe(1);
  });

  it('stores the refreshed film detail in its own entry', async () => {
    vi.spyOn(lookup, 'refreshFilm').mockImplementation(async (key) => {
      if (lookup.film?.key === key) lookup.film = { ...lookup.film, loading: false };
    });
    await screens.go('diary');
    await screens.openFilm(film(1), null);
    await screens.nav.idle();
    expect(screens.nav.top().lookup.film?.open.filmId).toBe(1);
    expect(screens.nav.top().lookup.film?.detail).toBeNull();
    await pressBack();
    expect(screens.view).toBe('diary');
  });

  it('does not write a late film refresh into the screen the user moved to', async () => {
    let finish!: () => void;
    vi.spyOn(lookup, 'refreshFilm').mockReturnValue(new Promise<void>((r) => (finish = r)));
    const opened = screens.openFilm(film(1), null);
    await screens.nav.idle();
    screens.openSettings();
    await screens.nav.idle();
    finish();
    await opened;
    await screens.nav.idle();
    expect(screens.nav.top().view).toBe('settings');
    await pressBack();
    expect(screens.view).toBe('lookup');
    expect(lookup.film?.open.filmId).toBe(1);
  });
});
