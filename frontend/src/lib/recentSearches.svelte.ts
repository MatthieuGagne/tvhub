import type { SearchView } from './navTabs';

const KEY = 'tvhub.recentSearches';
export const RECENT_LIMIT = 10;

export type RecentSearch = { query: string; segment: Extract<SearchView, 'all' | 'lookup'> };

function normalize(q: string): string {
  return q.trim().replace(/\s+/g, ' ').toLocaleLowerCase();
}

export class RecentSearches {
  items = $state<RecentSearch[]>([]);
  #storage: Storage | null;

  constructor(storage: Storage | null = null) {
    this.#storage = storage;
    this.#load();
  }

  #load() {
    if (!this.#storage) return;
    try {
      const raw = this.#storage.getItem(KEY);
      this.items = raw ? (JSON.parse(raw) as RecentSearch[]) : [];
    } catch {
      this.items = [];
    }
  }

  #save() {
    this.#storage?.setItem(KEY, JSON.stringify(this.items));
  }

  add(query: string, segment: RecentSearch['segment']) {
    const q = normalize(query);
    if (!q) return;
    this.items = [
      { query: query.trim().replace(/\s+/g, ' '), segment },
      ...this.items.filter((i) => normalize(i.query) !== q),
    ].slice(0, RECENT_LIMIT);
    this.#save();
  }

  dismiss(query: string) {
    const q = normalize(query);
    this.items = this.items.filter((i) => normalize(i.query) !== q);
    this.#save();
  }

  clear() {
    this.items = [];
    this.#save();
  }
}

export const recentSearches = new RecentSearches(typeof localStorage !== 'undefined' ? localStorage : null);
