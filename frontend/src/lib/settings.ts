import { loadDevices } from './devices';

export type Settings = { baseUrl: string; token: string; tvMac: string | null };

const KEY = 'tvhub.settings';

export function loadSettings(): Settings {
  let raw: Record<string, unknown>;
  try {
    raw = JSON.parse(localStorage.getItem(KEY) ?? '{}');
  } catch {
    raw = {};
  }
  const baseUrl = typeof raw.baseUrl === 'string' ? raw.baseUrl : '';
  const token = typeof raw.token === 'string' ? raw.token : '';
  let tvMac = typeof raw.tvMac === 'string' ? raw.tvMac : null;
  // Migrate the pre-#73 single-IP selection: resolve the MAC of the device that held it.
  if (!tvMac && typeof raw.tvIp === 'string') {
    tvMac = loadDevices().find((d) => d.ip === raw.tvIp)?.mac ?? null;
    localStorage.setItem(KEY, JSON.stringify({ baseUrl, token, tvMac }));
  }
  return { baseUrl, token, tvMac };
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
