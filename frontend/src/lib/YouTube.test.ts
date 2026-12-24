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
const HIT2: YouTubeVideo = { video_id: 'abc123', title: 'Second Video', channel: 'Other', thumbnail_url: '' };

describe('YouTube screen', () => {
  it('searches, lists results, and launches the tapped video', async () => {
    const search = vi.spyOn(api, 'youtubeSearch').mockResolvedValue({ items: [HIT], has_more: false, next: null, total: null });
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

  it('loads more results on demand', async () => {
    const search = vi
      .spyOn(api, 'youtubeSearch')
      .mockResolvedValueOnce({ items: [HIT], has_more: true, next: 'TOKEN', total: null })
      .mockResolvedValueOnce({ items: [HIT2], has_more: false, next: null, total: null });

    const component = mount(YouTube, { target: document.body, props: { tvDown: false } });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'rick astley';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Rick Astley'));

    const more = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'More results')!;
    more.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Second Video'));
    expect(search).toHaveBeenNthCalledWith(2, 'rick astley', 'TOKEN');
    expect(document.body.textContent).toContain('Rick Astley');
    const buttons = [...document.body.querySelectorAll('button')].map((b) => b.textContent);
    expect(buttons).not.toContain('More results');
  });

  it('dedupes overlapping results from the next page', async () => {
    // YouTube's search index is non-deterministic: page 2 can repeat videos already
    // on page 1. Keying by video_id must not collide.
    const DUP: YouTubeVideo = { video_id: 'dQw4w9WgXcQ', title: 'Rick Astley (again)', channel: 'RickAstleyVEVO', thumbnail_url: '' };
    const search = vi
      .spyOn(api, 'youtubeSearch')
      .mockResolvedValueOnce({ items: [HIT], has_more: true, next: 'TOKEN', total: null })
      .mockResolvedValueOnce({ items: [DUP, HIT2], has_more: false, next: null, total: null });

    const component = mount(YouTube, { target: document.body, props: { tvDown: false } });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'rick astley';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLButtonElement>('button[type="submit"]')!.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Rick Astley'));

    const more = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'More results')!;
    more.click();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Second Video'));

    // the duplicate is dropped, the new video is added
    expect(document.body.textContent).toContain('Rick Astley');
    expect(document.body.textContent).not.toContain('(again)');
    expect(document.body.textContent).toContain('Second Video');
  });
});
