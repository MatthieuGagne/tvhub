import { describe, type Page } from './api';

export type PagedList<T> = {
  readonly items: T[] | null;
  readonly total: number | null;
  /** Cursor of the next page. */
  readonly next: string | null;
  readonly hasMore: boolean;
  readonly loading: boolean;
  readonly loadingMore: boolean;
  readonly error: string | null;
  loadInitial(): Promise<void>;
  loadMore(): Promise<void>;
  reset(): void;
  /** Drops the loaded pages and fetches the first one again. */
  refresh(): Promise<void>;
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
  let initialPromise: Promise<void> | null = null;

  async function loadInitial() {
    if (items !== null) return;
    if (initialPromise) return initialPromise;
    const gen = generation;
    loading = true;
    error = null;
    const promise = (async () => {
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
    })();
    initialPromise = promise;
    // Clear only if still current, so a reset() plus a newer loadInitial is not clobbered; a failed
    // load leaves it cleared so the next call retries instead of returning the settled promise.
    void promise.finally(() => {
      if (initialPromise === promise) initialPromise = null;
    });
    return promise;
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
    initialPromise = null;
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
    get next() { return next; },
    get hasMore() { return hasMore; },
    get loading() { return loading; },
    get loadingMore() { return loadingMore; },
    get error() { return error; },
    loadInitial,
    loadMore,
    reset,
    refresh() {
      reset();
      return loadInitial();
    },
  };
}
