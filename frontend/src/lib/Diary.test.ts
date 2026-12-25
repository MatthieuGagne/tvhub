import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type DiaryEntry } from './api';
import Diary from './Diary.svelte';
import { clearListCaches } from './listCache.svelte';

let destroy: (() => void) | null = null;
afterEach(() => {
  destroy?.();
  destroy = null;
  clearListCaches();
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const entry = (id: number, watched_date: string) =>
  ({ id, film_id: id, title: `Film ${id}`, year: null, poster_url: null, watched_date, rating: null, rewatch: false, review_text: null, tags: null }) as unknown as DiaryEntry;

describe('Diary month grouping', () => {
  it('heads each month once, including the first day of a month', async () => {
    vi.spyOn(api, 'letterboxdStatus').mockResolvedValue({ enabled: false, counts: { pending: 0, failed: 0, dirty: 0, deleted: 0 } } as never);
    vi.spyOn(api, 'diary').mockResolvedValue({
      items: [entry(1, '2026-12-20'), entry(2, '2026-12-01'), entry(3, '2026-11-30')],
      has_more: false,
      next: null,
      total: 3,
    });
    const component = mount(Diary, { target: document.body, props: { onopen: () => {} } });
    destroy = () => unmount(component);
    flushSync();
    await vi.waitFor(() => expect(document.body.textContent).toContain('Film 3'));

    const months = [...document.body.querySelectorAll('h2.month')].map((h) => h.textContent);
    expect(months).toEqual(['December 2026', 'November 2026']);
    const groups = [...document.body.querySelectorAll('.month-group')].map((g) => g.textContent ?? '');
    expect(groups[0]).toContain('Film 2');
    expect(groups[1]).toContain('Film 3');
  });
});
