export function normalizeTitle(text: string): string {
  return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
}

/** Case/space/accent-insensitive substring match; an empty query matches everything (browse). */
export function titleMatches(title: string, query: string): boolean {
  const q = query.trim();
  if (!q) return true;
  const nq = normalizeTitle(q);
  return normalizeTitle(title).includes(nq);
}
