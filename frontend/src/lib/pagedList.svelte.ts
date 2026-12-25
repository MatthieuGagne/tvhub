import { describe, type Page } from './api';

export type PagedList<T> = {
  readonly items: T[] | null;
  readonly total: number | null;
  readonly hasMore: boolean;
  readonly loading: boolean;
  readonly loadingMore: boolean;
  readonly error: string | null;
  loadInitial(): Promise<void>;
  loadMore(): Promise<void>;
  reset(): void;
};

export function createPagedList<T>(
  fetchPage: (next: string | null) => Promise<Page<T>>,
  initial?: { items: T[]; next: string | null; hasMore: boolean; total: number | null } | null,
): PagedList<T> {
  let items = $state<T[] | null>(initial ? initial.items : null);
  let total = $state<number | null>(initial?.total ?? null);
  let next = $state<string | null>(initial?.next ?? null);
  let hasMore = $state(initial?.hasMore ?? false);
  let loading = $state(false);
  let loadingMore = $state(false);
  let error = $state<string | null>(null);
  let generation = 0;
  let firstPage: Promise<void> | null = null;

  /** Fetches the first page unless loaded; concurrent callers share one request. */
  function loadInitial() {
    if (items !== null) return Promise.resolve();
    if (firstPage) return firstPage;
    const pending = fetchInitial().finally(() => {
      if (firstPage === pending) firstPage = null;
    });
    firstPage = pending;
    return pending;
  }

  async function fetchInitial() {
    const gen = generation;
    loading = true;
    error = null;
    try {
      const page = await fetchPage(null);
      if (gen !== generation) return;
      items = page.items;
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      if (gen !== generation) return;
      error = describe(e);
    } finally {
      if (gen === generation) loading = false;
    }
  }

  async function loadMore() {
    if (items === null || !hasMore || loadingMore) return;
    const gen = generation;
    loadingMore = true;
    error = null;
    try {
      const page = await fetchPage(next);
      if (gen !== generation) return;
      items = [...items, ...page.items];
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      if (gen !== generation) return;
      error = describe(e);
    } finally {
      if (gen === generation) loadingMore = false;
    }
  }

  function reset() {
    generation += 1;
    firstPage = null;
    items = null;
    total = null;
    next = null;
    hasMore = false;
    loading = false;
    loadingMore = false;
    error = null;
  }

  return {
    get items() { return items; },
    get total() { return total; },
    get hasMore() { return hasMore; },
    get loading() { return loading; },
    get loadingMore() { return loadingMore; },
    get error() { return error; },
    loadInitial,
    loadMore,
    reset,
  };
}
