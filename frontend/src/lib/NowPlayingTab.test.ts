import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, type SearchHit } from './api';
import NowPlayingTab from './NowPlayingTab.svelte';
import { nowPlaying } from './nowPlayingStore.svelte';

let destroy: (() => void) | null = null;

const tvNow = { app: { id: 'netflix', name: 'Netflix' }, state: 'play', position_s: 0, duration_s: 0 };

beforeEach(() => {
  vi.spyOn(api, 'health').mockResolvedValue({ tv: 'connected', wakeable: true, waking: false, wake_error: null });
  vi.spyOn(api, 'nowPlaying').mockResolvedValue(tvNow);
  vi.spyOn(api, 'currentSessions').mockResolvedValue({ open: null, continue_watching: [] });
  vi.spyOn(api, 'appIconUrl').mockReturnValue('');
});

afterEach(() => {
  destroy?.();
  destroy = null;
  nowPlaying.tvNow = null;
  nowPlaying.sessions = null;
  nowPlaying.tvStatus = null;
  nowPlaying.sessionsError = null;
  nowPlaying.statusError = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

function render() {
  const component = mount(NowPlayingTab, { target: document.body, props: { onopen: () => {} } });
  destroy = () => unmount(component);
  flushSync();
}

function button(container: Element, label: RegExp): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find((b) => label.test(b.textContent ?? ''));
  if (!found) throw new Error(`No button matching ${label}`);
  return found as HTMLButtonElement;
}

describe('Now Playing match panel', () => {
  it('opens the panel, searches, and attaches a chosen result to the playing app', async () => {
    render();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Match a film'));

    button(document.body, /match a film/i).click();
    flushSync();
    expect(document.body.querySelector('input')?.placeholder).toBe('Which film is playing?');
    expect(document.body.textContent).toContain('Cancel');

    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    const search = vi.spyOn(api, 'search').mockResolvedValue({ items: [hit], has_more: false, next: null, total: null });
    vi.spyOn(api, 'film').mockResolvedValue({ film: { id: 7 } } as never);
    const attach = vi.spyOn(api, 'attach').mockResolvedValue({} as never);

    const input = document.body.querySelector('input')!;
    input.value = 'inland';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(document.body.textContent).toContain('Inland Empire'));
    expect(search).toHaveBeenCalledWith('inland');

    const card = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.includes('Inland Empire'))!;
    card.click();
    await vi.waitFor(() => expect(attach).toHaveBeenCalledWith(7, 'netflix'));
  });

  it('closes the panel on Cancel without searching', async () => {
    render();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Match a film'));

    button(document.body, /match a film/i).click();
    flushSync();
    expect(document.body.querySelector('input')?.placeholder).toBe('Which film is playing?');

    button(document.body, /^Cancel$/).click();
    flushSync();
    expect(document.body.querySelector('input')).toBeNull();
    expect(document.body.textContent).toContain('Match a film');
  });
});
