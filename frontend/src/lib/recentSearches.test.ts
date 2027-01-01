import { describe, expect, it } from 'vitest';
import { RECENT_LIMIT, RecentSearches } from './recentSearches.svelte';

function storage(): Storage {
  const m = new Map<string, string>();
  return {
    getItem: (k: string) => m.get(k) ?? null,
    setItem: (k: string, v: string) => void m.set(k, String(v)),
    removeItem: (k: string) => void m.delete(k),
    clear: () => m.clear(),
    key: () => null,
    get length() {
      return m.size;
    },
  } as unknown as Storage;
}

describe('RecentSearches', () => {
  it('adds most-recent-first and dedupes case/space-insensitively', () => {
    const s = new RecentSearches(storage());
    s.add('The Matrix', 'all');
    s.add('Dune', 'lookup');
    s.add('  the   matrix ', 'lookup');
    expect(s.items.map((i) => i.query)).toEqual(['the matrix', 'Dune']);
    expect(s.items[0].segment).toBe('lookup');
  });

  it('prunes to the limit', () => {
    const s = new RecentSearches(storage());
    for (let i = 0; i < RECENT_LIMIT + 3; i++) s.add(`q${i}`, 'all');
    expect(s.items.length).toBe(RECENT_LIMIT);
    expect(s.items[0].query).toBe(`q${RECENT_LIMIT + 2}`);
  });

  it('dismisses one entry and clears all', () => {
    const s = new RecentSearches(storage());
    s.add('A', 'all');
    s.add('B', 'lookup');
    s.dismiss('a');
    expect(s.items.map((i) => i.query)).toEqual(['B']);
    s.clear();
    expect(s.items).toEqual([]);
  });

  it('persists to storage and reloads', () => {
    const st = storage();
    const a = new RecentSearches(st);
    a.add('Persisted', 'all');
    const b = new RecentSearches(st);
    expect(b.items.map((i) => i.query)).toEqual(['Persisted']);
  });

  it('ignores blank queries', () => {
    const s = new RecentSearches(storage());
    s.add('   ', 'all');
    expect(s.items).toEqual([]);
  });
});
