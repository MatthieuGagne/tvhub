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

  async function loadInitial() {
    if (items !== null) return;
    loading = true;
    error = null;
    try {
      const page = await fetchPage(null);
      items = page.items;
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      error = describe(e);
    } finally {
      loading = false;
    }
  }

  async function loadMore() {
    if (items === null || !hasMore || loadingMore) return;
    loadingMore = true;
    error = null;
    try {
      const page = await fetchPage(next);
      items = [...items, ...page.items];
      total = page.total;
      next = page.next;
      hasMore = page.has_more;
    } catch (e) {
      error = describe(e);
    } finally {
      loadingMore = false;
    }
  }

  function reset() {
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
