export type MenuItem = { label: string; action: () => void };
export type PanelKind = 'playlist' | 'log';

const SEP = ' · ';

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

export function availabilityBadge(available: string[] | null): { text: string; ok: boolean } | null {
  if (available === null) return null;
  return available.length ? { text: available.join(SEP), ok: true } : { text: 'Not on your services', ok: false };
}
