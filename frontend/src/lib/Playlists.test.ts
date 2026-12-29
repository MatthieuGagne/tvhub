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

const ENTRY = (id: number): PlaylistEntry => ({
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
});

describe('Playlists detail paging', () => {
  it('loads page 1 and appends the next page when the sentinel fires', async () => {
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    playlistsCache.items = [{ id: 1, name: 'À voir', description: null, source: 'local', remove_when_watched: false, film_count: 3, poster_url: null }];
    const playlist = vi
      .spyOn(api, 'playlist')
      .mockResolvedValueOnce({ playlist: playlistsCache.items![0]!, items: [ENTRY(1), ENTRY(2)], has_more: true, next: '2', total: 3 })
      .mockResolvedValueOnce({ playlist: playlistsCache.items![0]!, items: [ENTRY(3)], has_more: false, next: null, total: 3 });

    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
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
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    playlistsCache.items = [{ id: 1, name: 'À voir', description: null, source: 'local', remove_when_watched: false, film_count: 3, poster_url: null }];
    const summary = playlistsCache.items![0]!;
    const playlist = vi
      .spyOn(api, 'playlist')
      .mockResolvedValue({ playlist: summary, items: [ENTRY(0), ENTRY(1)], has_more: false, next: null, total: 2 });
    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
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

describe('Playlists drag to reorder', () => {
  it('moves the dragged film to the absolute position it is dropped on, then reloads', async () => {
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    playlistsCache.items = [{ id: 1, name: 'À voir', description: null, source: 'local', remove_when_watched: false, film_count: 3, poster_url: null }];
    const summary = playlistsCache.items![0]!;
    const playlist = vi.spyOn(api, 'playlist').mockResolvedValue({ playlist: summary, items: [ENTRY(1), ENTRY(2), ENTRY(3)], has_more: false, next: null, total: 3 });
    const moveFilm = vi.spyOn(api, 'moveFilm').mockResolvedValue({ moved: true });
    // Cards stacked 100px apart.
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      const i = [...(this.parentElement?.children ?? [])].indexOf(this);
      return { top: i * 100, height: 100, bottom: i * 100 + 100, left: 0, right: 0, width: 0, x: 0, y: i * 100, toJSON() {} } as DOMRect;
    });

    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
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
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    playlistsCache.items = [{ id: 1, name: 'À voir', description: null, source: 'local', remove_when_watched: false, film_count: 1, poster_url: null }];
    vi.spyOn(api, 'playlist').mockResolvedValue({ playlist: playlistsCache.items![0]!, items: [ENTRY(1)], has_more: false, next: null, total: 1 });
    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();
    await vi.waitFor(() => expect(document.querySelector('.drag-handle')).not.toBeNull());
    const select = document.querySelector<HTMLSelectElement>('select[aria-label="Sort"]')!;
    select.value = 'title';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await vi.waitFor(() => expect(document.querySelector('.drag-handle')).toBeNull());
  });
});
