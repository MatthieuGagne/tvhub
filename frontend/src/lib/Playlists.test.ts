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

const SUMMARY = { id: 1, name: 'À voir', description: null, source: 'local' as const, remove_when_watched: false, film_count: 3, poster_url: null };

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
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    vi.spyOn(api, 'refreshOffers').mockResolvedValue({ status: 'started' });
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
    vi.spyOn(api, 'refreshOffers').mockResolvedValue({ status: 'started' });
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

describe('Playlists availability badges', () => {
  it('shows each entry’s available services, or not on your services, and nothing when unknown', async () => {
    vi.stubGlobal('IntersectionObserver', MockIntersectionObserver);
    vi.spyOn(api, 'refreshOffers').mockResolvedValue({ status: 'started' });
    playlistsCache.items = [SUMMARY];
    vi.spyOn(api, 'playlist').mockResolvedValue({
      playlist: SUMMARY,
      items: [ENTRY(1, ['Tubi']), ENTRY(2, []), ENTRY(3, null)],
      has_more: false,
      next: null,
      total: 3,
    });

    const component = mount(Playlists, {
      target: document.body,
      props: { playlist: 1, onopen: () => {}, onplaylist: () => {}, onclose: () => {}, onfind: () => {}, onrecommended: () => {} },
    });
    destroy = () => unmount(component);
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
