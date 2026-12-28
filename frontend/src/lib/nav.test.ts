import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createNav, type Nav } from './nav';

type Screen = { view: string; id?: number };

let nav: Nav<Screen>;
let restored: Screen[];

function memoryStorage(): Storage {
  const data = new Map<string, string>();
  return {
    get length() {
      return data.size;
    },
    clear: () => data.clear(),
    getItem: (k) => data.get(k) ?? null,
    key: (i) => [...data.keys()][i] ?? null,
    removeItem: (k) => void data.delete(k),
    setItem: (k, v) => void data.set(k, v),
  };
}

// What Android Back does: MainActivity calls WebView.goBack(), which fires popstate.
async function pressBack() {
  const popped = new Promise((resolve) => window.addEventListener('popstate', resolve, { once: true }));
  history.back();
  await popped;
  await nav.idle();
}

function start(root: Screen, store = memoryStorage(), version = '1'): Screen {
  nav?.dispose();
  restored = [];
  nav = createNav<Screen>({ root, onRestore: (s) => restored.push(s), storage: store, version });
  return nav.top();
}

afterEach(() => nav.dispose());

describe('nav back stack', () => {
  beforeEach(() => {
    start({ view: 'lookup' });
  });

  it('Back from a pushed screen restores the one below', async () => {
    await nav.push({ view: 'playlists' });
    await nav.push({ view: 'playlists', id: 4 });
    await pressBack();
    expect(restored).toEqual([{ view: 'playlists' }]);
    await pressBack();
    expect(restored.at(-1)).toEqual({ view: 'lookup' });
  });

  it('Back closes an open layer without changing the screen', async () => {
    await nav.push({ view: 'playlists' });
    const closed = vi.fn();
    nav.openLayer(closed);
    await nav.idle();
    await pressBack();
    expect(closed).toHaveBeenCalledOnce();
    expect(restored).toEqual([]);
    await pressBack();
    expect(restored).toEqual([{ view: 'lookup' }]);
  });

  it('closing a layer from the UI removes its entry, so the next Back leaves the screen', async () => {
    await nav.push({ view: 'playlists' });
    const closed = vi.fn();
    const release = nav.openLayer(closed);
    await nav.idle();
    release();
    await nav.idle();
    expect(closed).not.toHaveBeenCalled();
    await pressBack();
    expect(restored).toEqual([{ view: 'lookup' }]);
  });

  it('a layer closed and another opened in the same tick leaves only the new one', async () => {
    const menu = vi.fn();
    const panel = vi.fn();
    const releaseMenu = nav.openLayer(menu);
    await nav.idle();
    releaseMenu();
    nav.openLayer(panel);
    await nav.idle();
    expect(nav.depth()).toBe(1);
    await pressBack();
    expect(panel).toHaveBeenCalledOnce();
    expect(menu).not.toHaveBeenCalled();
    expect(nav.depth()).toBe(0);
  });

  it('Back skips the entry of a layer whose screen was left', async () => {
    await nav.push({ view: 'playlists' });
    const release = nav.openLayer(() => {});
    await nav.push({ view: 'lookup', id: 9 });
    release(); // the playlist screen unmounted under the film
    await nav.idle();
    await pressBack();
    expect(restored).toEqual([{ view: 'playlists' }]);
    expect(nav.depth()).toBe(1);
  });

  it('backToRoot closes layers and returns to the first screen', async () => {
    await nav.push({ view: 'diary' });
    const closed = vi.fn();
    nav.openLayer(closed);
    await nav.push({ view: 'lookup', id: 3 });
    await nav.backToRoot();
    expect(closed).toHaveBeenCalledOnce();
    expect(restored.at(-1)).toEqual({ view: 'lookup' });
    expect(nav.depth()).toBe(0);
  });

  it('replace updates the current screen in place', async () => {
    await nav.push({ view: 'lookup', id: 1 });
    await nav.replace({ view: 'lookup', id: 2 });
    await nav.push({ view: 'playlists' });
    await pressBack();
    expect(restored).toEqual([{ view: 'lookup', id: 2 }]);
  });
});

describe('nav persistence', () => {
  it('a relaunch rebuilds the saved screens, so Back still walks them', async () => {
    const store = memoryStorage();
    start({ view: 'lookup' }, store);
    await nav.push({ view: 'playlists' });
    await nav.push({ view: 'playlists', id: 4 });
    nav.openLayer(() => {}); // layers are not saved
    await nav.idle();

    history.replaceState(null, ''); // cold start: a fresh page with no history of its own
    expect(start({ view: 'lookup' }, store)).toEqual({ view: 'playlists', id: 4 });
    expect(nav.depth()).toBe(2);
    await pressBack();
    expect(restored).toEqual([{ view: 'playlists' }]);
  });

  it('screens saved by another app version are dropped, so a changed screen shape cannot break startup', async () => {
    const store = memoryStorage();
    start({ view: 'lookup' }, store, '0.7.13');
    await nav.push({ view: 'playlists', id: 4 });
    await nav.idle();

    history.replaceState(null, '');
    expect(start({ view: 'lookup' }, store, '0.7.14')).toEqual({ view: 'lookup' });
    expect(nav.depth()).toBe(0);
  });

  it('the pre-versioning save format is dropped', () => {
    const store = memoryStorage();
    store.setItem('tvhub.nav', JSON.stringify([{ screen: { view: 'playlists', id: 4 }, scroll: 0 }]));
    history.replaceState(null, '');
    expect(start({ view: 'lookup' }, store)).toEqual({ view: 'lookup' });
  });
});
