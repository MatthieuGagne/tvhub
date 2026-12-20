export type Settings = { baseUrl: string; token: string; tvIp: string | null; tvName: string | null };

const KEY = 'tvhub.settings';
const DEFAULTS: Settings = { baseUrl: '', token: '', tvIp: null, tvName: null };

export function loadSettings(): Settings {
  try {
    return { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) ?? '{}') };
  } catch {
    return { ...DEFAULTS };
  }
}

/** A blank token input keeps the saved token; a non-blank value replaces it. */
export function resolveToken(input: string, saved: string): string {
  const next = input.trim();
  return next || saved;
}

export function saveSettings(patch: Partial<Settings>): Settings {
  const next = { ...loadSettings(), ...patch };
  next.baseUrl = next.baseUrl.trim().replace(/\/+$/, '');
  localStorage.setItem(KEY, JSON.stringify(next));
  return next;
}
