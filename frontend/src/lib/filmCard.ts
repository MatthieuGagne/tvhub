import type { RecommendationItem, RecommendationSlot, RentalApp, RentalOffer } from './api';

export type MenuItem = { label: string; action: () => void };
export type PanelKind = 'playlist' | 'log';

const SEP = ' · ';

export const SLOT_LABEL: Record<RecommendationSlot, string> = { new: 'New', gem: 'Gem', classic: 'Classic' };

export function scoreLine(
  i: Pick<RecommendationItem, 'score' | 'taste_score' | 'ranker_fit' | 'vote_average'>,
): string {
  const parts = [`${Math.round(i.score)}`];
  if (i.ranker_fit !== null) parts.push(`fit ${Math.round(i.ranker_fit)}%`);
  else if (i.taste_score !== null) parts.push(`taste ${Math.round(i.taste_score)}`);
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

const rentalKindLabel = (r: RentalOffer): string => (r.kind === 'rent' ? 'Rent' : 'Buy');

export function rentalLine(r: RentalOffer): string {
  return metaLine([r.service_name, rentalKindLabel(r), r.price, r.qualities.join('/'), r.vf && 'VF']);
}

/** The rent/buy button: on the film's page in the TV app, or the app's home when the store link has no id. */
export function rentalAction(r: RentalOffer & { tv: RentalApp }): string {
  const kind = rentalKindLabel(r);
  return r.tv.content_id
    ? `${kind} on ${r.tv.service_name} · ${r.price}`
    : `Open ${r.tv.service_name} to ${kind.toLowerCase()} · ${r.price}`;
}

export function availabilityBadge(available: string[] | null): { text: string; ok: boolean } | null {
  if (available === null) return null;
  return available.length ? { text: available.join(SEP), ok: true } : { text: 'Not on your services', ok: false };
}
