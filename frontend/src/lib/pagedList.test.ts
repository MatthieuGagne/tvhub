import { describe, expect, it, vi } from 'vitest';
import { createPagedList } from './pagedList.svelte';
import type { Page } from './api';

const page = (items: number[], next: string | null, hasMore: boolean, total: number | null = null): Page<number> =>
  ({ items, next, has_more: hasMore, total });

describe('createPagedList', () => {
  it('loads the first page then appends until exhausted', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1, 2], '2', true, 5))
      .mockResolvedValueOnce(page([3, 4], '4', true, 5))
      .mockResolvedValueOnce(page([5], null, false, 5));
    const list = createPagedList<number>((next) => fetchPage(next));

    await list.loadInitial();
    expect(list.items).toEqual([1, 2]);
    expect(list.hasMore).toBe(true);

    await list.loadMore();
    expect(list.items).toEqual([1, 2, 3, 4]);
    await list.loadMore();
    expect(list.items).toEqual([1, 2, 3, 4, 5]);
    expect(list.hasMore).toBe(false);

    expect(fetchPage).toHaveBeenNthCalledWith(2, '2');
    expect(fetchPage).toHaveBeenNthCalledWith(3, '4');
  });

  it('does not double-fetch while a page is in flight', async () => {
    let resolve!: (p: Page<number>) => void;
    const pending = new Promise<Page<number>>((r) => (resolve = r));
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1, 2], '2', true, 5))
      .mockReturnValueOnce(pending);
    const list = createPagedList<number>(fetchPage);
    await list.loadInitial();
    const first = list.loadMore();
    const second = list.loadMore();
    resolve(page([3, 4], '4', true, 5));
    await Promise.all([first, second]);
    expect(fetchPage).toHaveBeenCalledTimes(2);
    expect(list.items).toEqual([1, 2, 3, 4]);
  });

  it('keeps loaded items and stays retryable after an error', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1], '1', true, 2))
      .mockRejectedValueOnce(new Error('boom'));
    const list = createPagedList<number>(fetchPage);
    await list.loadInitial();
    await list.loadMore();
    expect(list.items).toEqual([1]);
    expect(list.error).toBeTruthy();
    expect(list.hasMore).toBe(true);
  });

  it('discards a loadMore in flight that resolves after reset', async () => {
    let resolve!: (p: Page<number>) => void;
    const pending = new Promise<Page<number>>((r) => (resolve = r));
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page([1, 2], '2', true, 5))
      .mockReturnValueOnce(pending);
    const list = createPagedList<number>(fetchPage);
    await list.loadInitial();
    const more = list.loadMore();
    list.reset();
    resolve(page([3, 4], '4', true, 5));
    await more;
    expect(list.items).toBeNull();
    expect(list.total).toBeNull();
    expect(list.hasMore).toBe(false);
    expect(list.loadingMore).toBe(false);
    expect(list.error).toBeNull();
  });

  it('restores from an initial snapshot without refetching', async () => {
    const fetchPage = vi.fn();
    const list = createPagedList<number>(fetchPage, { items: [7, 8], next: '2', hasMore: true, total: 9 });
    await list.loadInitial();
    expect(list.items).toEqual([7, 8]);
    expect(fetchPage).not.toHaveBeenCalled();
  });

  it('a concurrent loadInitial shares the in-flight load instead of returning early', async () => {
    let resolve!: (p: Page<number>) => void;
    const pending = new Promise<Page<number>>((r) => (resolve = r));
    const fetchPage = vi.fn().mockReturnValueOnce(pending);
    const list = createPagedList<number>(fetchPage);

    const first = list.loadInitial();
    const second = list.loadInitial();
    expect(fetchPage).toHaveBeenCalledTimes(1);

    let secondDone = false;
    void second.then(() => (secondDone = true));
    await Promise.resolve();
    expect(secondDone).toBe(false); // still awaiting the in-flight page, not a resolved no-op

    resolve(page([1, 2], null, false, 2));
    await Promise.all([first, second]);
    expect(list.items).toEqual([1, 2]);
    expect(fetchPage).toHaveBeenCalledTimes(1);
  });
});
