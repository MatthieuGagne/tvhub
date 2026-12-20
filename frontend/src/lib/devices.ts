/** Roku TVs seen on the network, one record per MAC (grown into the device list by #73). */
export type Device = { mac: string; ip: string; name: string | null; lastSeen: number };

const KEY = 'tvhub.devices';
const MAC = /^([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})$/i;

function normalize(raw: string | undefined): string | null {
  const m = raw?.trim().match(MAC);
  return m ? m.slice(1).join(':').toLowerCase() : null;
}

/** The MAC of the interface the TV is using (`network-type`), else whichever one is reported. */
export function macFrom(info: Record<string, string>): string | null {
  const active = info['network-type'] === 'ethernet' ? 'ethernet-mac' : 'wifi-mac';
  return normalize(info[active]) ?? normalize(info['wifi-mac']) ?? normalize(info['ethernet-mac']);
}

export function loadDevices(): Device[] {
  try {
    const list = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(list) ? list.filter((d) => typeof d?.mac === 'string' && typeof d?.ip === 'string') : [];
  } catch {
    return [];
  }
}

export function rememberDevice(ip: string, info: Record<string, string>): void {
  const mac = macFrom(info);
  if (!mac) return;
  const name = info['user-device-name'] || info['friendly-device-name'] || null;
  const others = loadDevices().filter((d) => d.mac !== mac && d.ip !== ip);
  localStorage.setItem(KEY, JSON.stringify([...others, { mac, ip, name, lastSeen: Date.now() }]));
}

export function deviceAt(ip: string): Device | undefined {
  return loadDevices().find((d) => d.ip === ip);
}
