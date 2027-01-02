import type { SearchHit, TouTvTitle } from './api';

/** The display name the backend puts in `SearchHit.available` for TOU.TV (mirrors rule_for('toutv').name). */
export const TOUTV_SERVICE = 'ICI TOU.TV';

export type MergedRow =
  | { kind: 'tmdb'; hit: SearchHit }
  | { kind: 'toutv'; title: TouTvTitle };

/** TMDB hits first, then TOU.TV titles whose tmdb_id is not among the TMDB hits (series + unmatched films). */
export function mergeResults(tmdb: SearchHit[], toutv: TouTvTitle[]): MergedRow[] {
  const ids = new Set(tmdb.map((h) => h.tmdb_id));
  const only = toutv.filter((t) => t.tmdb_id === null || !ids.has(t.tmdb_id));
  return [
    ...tmdb.map((hit): MergedRow => ({ kind: 'tmdb', hit })),
    ...only.map((title): MergedRow => ({ kind: 'toutv', title })),
  ];
}

/** Union of service names across TMDB hits (no TOU.TV rows). */
export function serviceOptions(hits: SearchHit[]): string[] {
  return [...new Set(hits.flatMap((h) => h.available))];
}

/** Union of service names across rows; TOU.TV rows contribute TOUTV_SERVICE. */
export function chipOptions(rows: MergedRow[]): string[] {
  const names = new Set<string>();
  for (const r of rows) {
    if (r.kind === 'tmdb') for (const n of r.hit.available) names.add(n);
    else names.add(TOUTV_SERVICE);
  }
  return [...names];
}

/** Rows available on `service`; a TOU.TV row matches only the TOU.TV service. */
export function filterByService(rows: MergedRow[], service: string): MergedRow[] {
  return rows.filter((r) =>
    r.kind === 'tmdb' ? r.hit.available.includes(service) : service === TOUTV_SERVICE,
  );
}

/** A selected service that left the current results is cleared (a filter with no matches shows nothing). */
export function reconcileSelection(selected: string | null, options: string[]): string | null {
  return selected !== null && options.includes(selected) ? selected : null;
}
