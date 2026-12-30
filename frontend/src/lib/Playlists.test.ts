import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type PlaylistEntry } from './api';
import { clearListCaches, playlistsCache } from './listCache.svelte';
import Playlists from './Playlists.svelte';

class MockIntersectionObserver {
  static instances: MockIntersectionObserver[] = [];
  cb: IntersectionObserverCallback;
  constructor(cb: IntersectionObserverCallback) {
    this.cb = cb;
    MockIntersectionObserver.instances.push(this);
  }
  observe() {}
  unobserve() {}
  disconnect() {}
  trigger(isIntersecting: boolean) {
    this.cb([{ isIntersecting } as IntersectionObserverEntry], this as unknown as IntersectionObserver);
  }
}

let destroy: (() => void) | null = null;
afterEach(() => {
  destroy?.();
  destroy = null;
  MockIntersectionObserver.instances = [];
  clearListCaches();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

function givenPlaylist() {
  vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
  vi.spyOn(api, 'refreshOffers').mockResolvedValue({ status: 'started' });
  playlistsCache.items = [{ id: 1, name: 'À voir', description: null, source: 'local', remove_when_watched: false, film_count: 3, poster_url: null }];
  return playlistsCache.items[0];
}

function mountPlaylist() {
  const component = mount(Playlists, {
    target: document.body,
    props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
  });
  destroy = () => unmount(component);
}

const ENTRY = (id: number, available: string[] | null = null): PlaylistEntry => ({
  id,
  letterboxd_slug: null,
  title: `Film ${id}`,
  year: null,
  poster_url: null,
  runtime: null,
  director: null,
  tmdb_id: null,
  justwatch_id: null,
  position: id,
  note: null,
  available,
});

describe('Playlists detail paging', () => {
  it('loads page 1 and appends the next page when the sentinel fires', async () => {
    const summary = givenPlaylist();
    const playlist = vi
      .spyOn(api, 'playlist')
      .mockResolvedValueOnce({ playlist: summary, items: [ENTRY(1), ENTRY(2)], has_more: true, next: '2', total: 3 })
      .mockResolvedValueOnce({ playlist: summary, items: [ENTRY(3)], has_more: false, next: null, total: 3 });

    mountPlaylist();
    flushSync();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 1'));

    MockIntersectionObserver.instances[0].trigger(true);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 3'));
    expect(playlist).toHaveBeenCalledTimes(2);
    expect(playlist).toHaveBeenNthCalledWith(2, 1, '2', { query: '', sort: 'position' });
  });
});

describe('Playlists detail search and sort', () => {
  it('refetches with the debounced query and the chosen sort', async () => {
    vi.useFakeTimers();
    const summary = givenPlaylist();
    const playlist = vi
      .spyOn(api, 'playlist')
      .mockResolvedValue({ playlist: summary, items: [ENTRY(0), ENTRY(1)], has_more: false, next: null, total: 2 });
    mountPlaylist();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 1'));

    const input = document.body.querySelector<HTMLInputElement>('input[type="search"]')!;
    input.value = 'fil';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    await vi.advanceTimersByTimeAsync(300);
    expect(playlist).toHaveBeenLastCalledWith(1, null, { query: 'fil', sort: 'position' });

    const select = document.body.querySelector<HTMLSelectElement>('select')!;
    select.value = 'title';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    await vi.waitFor(() => expect(playlist).toHaveBeenLastCalledWith(1, null, { query: 'fil', sort: 'title' }));
    vi.useRealTimers();
  });
});

describe('Playlists availability badges', () => {
  it('shows each entry’s available services, or not on your services, and nothing when unknown', async () => {
    const summary = givenPlaylist();
    vi.spyOn(api, 'playlist').mockResolvedValue({
      playlist: summary,
      items: [ENTRY(1, ['Tubi']), ENTRY(2, []), ENTRY(3, null)],
      has_more: false,
      next: null,
      total: 3,
    });

    mountPlaylist();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 3'));

    const cards = [...document.body.querySelectorAll('.film-card')].map((card) => ({
      title: card.querySelector('.film-card-text strong')?.textContent ?? null,
      badge: card.querySelector('.film-card-badge')?.textContent ?? null,
    }));
    expect(cards).toEqual([
      { title: 'Film 1', badge: 'Tubi' },
      { title: 'Film 2', badge: 'Not on your services' },
      { title: 'Film 3', badge: null },
    ]);
  });
});

describe('Playlists offers refresh', () => {
  it('starts an offers refresh on mount and shows no error when it fails', async () => {
    playlistsCache.items = [];
    const refresh = vi.spyOn(api, 'refreshOffers').mockRejectedValue(new Error('offline'));

    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: null, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
    await vi.waitFor(() => expect(refresh).toHaveBeenCalledTimes(1));
    flushSync();
    expect(document.body.querySelector('.error')).toBeNull();
  });
});

describe('Playlists drag to reorder', () => {
  it('moves the dragged film to the absolute position it is dropped on, then reloads', async () => {
    const summary = givenPlaylist();
    const playlist = vi.spyOn(api, 'playlist').mockResolvedValue({ playlist: summary, items: [ENTRY(1), ENTRY(2), ENTRY(3)], has_more: false, next: null, total: 3 });
    const moveFilm = vi.spyOn(api, 'moveFilm').mockResolvedValue({ moved: true });
    // Cards stacked 100px apart.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      const i = [...(this.parentElement?.children ?? [])].indexOf(this);
      return { top: i * 100, height: 100, bottom: i * 100 + 100, left: 0, right: 0, width: 0, x: 0, y: i * 100, toJSON() {} } as DOMRect;
    });

    mountPlaylist();
    flushSync();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 3'));

    const loads = playlist.mock.calls.length;
    const handle = document.querySelectorAll<HTMLElement>('.drag-handle')[0];
    handle.setPointerCapture = () => {};
    handle.dispatchEvent(new PointerEvent('pointerdown', { clientY: 50, button: 0, bubbles: true }));
    handle.dispatchEvent(new PointerEvent('pointermove', { clientY: 260, bubbles: true }));
    handle.dispatchEvent(new PointerEvent('pointerup', { clientY: 260, bubbles: true }));

    await vi.waitFor(() => expect(moveFilm).toHaveBeenCalledWith(1, 1, 3));
    await vi.waitFor(() => expect(playlist.mock.calls.length).toBeGreaterThan(loads));
  });

  it('hides the handle while the playlist is sorted another way', async () => {
    const summary = givenPlaylist();
    vi.spyOn(api, 'playlist').mockResolvedValue({ playlist: summary, items: [ENTRY(1)], has_more: false, next: null, total: 1 });
    mountPlaylist();
    flushSync();
    await vi.waitFor(() => expect(document.querySelector('.drag-handle')).not.toBeNull());
    const select = document.querySelector<HTMLSelectElement>('select[aria-label="Sort"]')!;
    select.value = 'title';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(document.querySelector('.drag-handle')).toBeNull());
  });
});
