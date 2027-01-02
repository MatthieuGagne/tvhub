import { describe, expect, it } from 'vitest';
import type { SearchHit, TouTvTitle } from './api';
import {
  TOUTV_SERVICE,
  chipOptions,
  filterByService,
  mergeResults,
  reconcileSelection,
} from './mergeSearch';

const hit = (tmdbId: number, available: string[]): SearchHit =>
  ({ title: `H${tmdbId}`, tmdb_id: tmdbId, available } as SearchHit);
const title = (tmdbId: number | null, name: string): TouTvTitle =>
  ({ title: name, tmdb_id: tmdbId } as TouTvTitle);

describe('mergeResults', () => {
  it('puts TMDB first and appends only non-duplicate TOU.TV titles', () => {
    const rows = mergeResults(
      [hit(1, ['Netflix']), hit(2, ['Crave'])],
      [title(1, 'dup film'), title(3, 'unmatched film'), title(null, 'a series')],
    );
    expect(rows.map((r) => r.kind)).toEqual(['tmdb', 'tmdb', 'toutv', 'toutv']);
    const toutv = rows.filter((r): r is { kind: 'toutv'; title: TouTvTitle } => r.kind === 'toutv');
    expect(toutv.map((r) => r.title.title)).toEqual(['unmatched film', 'a series']);
  });
});

describe('chipOptions', () => {
  it('unions service names and tags TOU.TV rows with the real label', () => {
    const rows = mergeResults([hit(1, ['Netflix', 'Crave']), hit(2, ['Netflix'])], [title(null, 'series')]);
    expect(chipOptions(rows).sort()).toEqual(['Crave', TOUTV_SERVICE, 'Netflix']);
  });

  it('one chip for TOU.TV: a TMDB film on TOU.TV and a series share the label', () => {
    const rows = mergeResults([hit(1, ['Netflix', TOUTV_SERVICE])], [title(null, 'series')]);
    expect(chipOptions(rows).filter((c) => c === TOUTV_SERVICE).length).toBe(1);
  });
});

describe('filterByService', () => {
  it('keeps rows on the service; TOU.TV rows match only the TOU.TV chip', () => {
    const rows = mergeResults([hit(1, ['Netflix']), hit(2, ['Crave']), hit(3, [TOUTV_SERVICE])], [title(null, 'series')]);
    expect(filterByService(rows, 'Netflix').map((r) => r.kind)).toEqual(['tmdb']);
    expect(filterByService(rows, TOUTV_SERVICE).map((r) => r.kind)).toEqual(['tmdb', 'toutv']);
  });
});

describe('reconcileSelection', () => {
  it('keeps the selection if still present, clears it otherwise', () => {
    expect(reconcileSelection('Netflix', ['Netflix', 'Crave'])).toBe('Netflix');
    expect(reconcileSelection('Netflix', ['Crave', 'Tubi'])).toBeNull();
    expect(reconcileSelection(null, ['Crave'])).toBeNull();
  });
});

