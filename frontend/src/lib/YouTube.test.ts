import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type YouTubeVideo } from './api';
import { tv } from './tv';
import YouTube from './YouTube.svelte';

let destroy: (() => void) | null = null;

afterEach(() => {
  destroy?.();
  destroy = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const HIT: YouTubeVideo = { video_id: 'dQw4w9WgXcQ', title: 'Rick Astley', channel: 'RickAstleyVEVO', thumbnail_url: '' };

describe('YouTube screen', () => {
  it('searches, lists results, and launches the tapped video', async () => {
    const search = vi.spyOn(api, 'youtubeSearch').mockResolvedValue({ results: [HIT] });
    const launch = vi.spyOn(tv, 'youtubeLaunch').mockResolvedValue(undefined as never);

    const component = mount(YouTube, { target: document.body, props: { tvDown: false } });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'rick astley';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await vi.waitFor(() => expect(search).toHaveBeenCalledWith('rick astley'));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Rick Astley'));

    const play = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.includes('Rick Astley'))!;
    play.click();
    await vi.waitFor(() => expect(launch).toHaveBeenCalledWith('dQw4w9WgXcQ'));
  });
});
