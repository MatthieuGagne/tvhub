import type { RecommendationItem, RecommendationSlot, RentalOffer } from './api';

export type MenuItem = { label: string; action: () => void };
export type PanelKind = 'playlist' | 'log';

const SEP = ' · ';

export const SLOT_LABEL: Record<RecommendationSlot, string> = { new: 'New', gem: 'Gem', classic: 'Classic' };

export function scoreLine(
  i: Pick<RecommendationItem, 'score' | 'taste_score' | 'director_boost' | 'llm_rank_score' | 'vote_average'>,
): string {
  const parts = [`${Math.round(i.score)}`];
  if (i.taste_score !== null) parts.push(`taste ${Math.round(i.taste_score)}`);
  if (i.director_boost) parts.push('+fav');
  if (i.llm_rank_score !== null) parts.push(`AI ${Math.round(i.llm_rank_score)}`);
  if (i.vote_average !== null) parts.push(`★${i.vote_average.toFixed(1)}`);
  return parts.join(SEP);
}

export function initials(title: string): string {
  return title
    .split(/\s+/)
    .map((word) => word.match(/\p{L}|\p{N}/u)?.[0] ?? '')
    .filter(Boolean)
    .slice(0, 2)
    .join('')
    .toUpperCase();
}

export function metaLine(parts: (string | number | null | undefined | false)[]): string {
  return parts.filter((p) => p !== null && p !== undefined && p !== false && p !== '').join(SEP);
}

/** Service names with " VF" after those whose offer has French audio. */
export function withVf(names: string[], vf: string[]): string[] {
  return names.map((name) => (vf.includes(name) ? `${name} VF` : name));
}

export function rentalLine(r: RentalOffer): string {
  return metaLine([r.service_name, r.kind === 'rent' ? 'Rent' : 'Buy', r.price, r.qualities.join('/'), r.vf && 'VF']);
}

export function availabilityBadge(available: string[] | null): { text: string; ok: boolean } | null {
  if (available === null) return null;
  return available.length ? { text: available.join(SEP), ok: true } : { text: 'Not on your services', ok: false };
}
