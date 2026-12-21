/** Roku TVs tvhub has seen, one record per MAC. MAC is identity; IP is a cache that can go stale. */
export type Device = {
  mac: string;
  name: string;
  model: string | null;
  location: string;
  ip: string | null;
  lastSeen: number;
};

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
    if (!Array.isArray(list)) return [];
    return list
      .filter((d) => typeof d?.mac === 'string')
      .map((d) => ({
        mac: d.mac,
        name: typeof d.name === 'string' ? d.name : '',
        model: typeof d.model === 'string' ? d.model : null,
        location: typeof d.location === 'string' ? d.location : '',
        ip: typeof d.ip === 'string' ? d.ip : null,
        lastSeen: typeof d.lastSeen === 'number' ? d.lastSeen : 0,
      }));
  } catch {
    return [];
  }
}

function save(devices: Device[]): void {
  localStorage.setItem(KEY, JSON.stringify(devices));
}

export function deviceByMac(mac: string): Device | undefined {
  return loadDevices().find((d) => d.mac === mac);
}

/**
 * Record (or refresh) a device. One record per MAC. `name` is written only while the
 * record has none (first sight); `ip`/`model`/`lastSeen` always refresh. A recycled
 * lease — another MAC seen at the same IP — marks the older record's IP stale rather
 * than deleting it, so its MAC stays available for Wake-on-LAN.
 */
export function upsertDevice(found: { mac: string; ip: string; name: string | null; model: string | null }): void {
  const existing = deviceByMac(found.mac);
  const name = existing?.name || found.name || found.model || found.ip;
  const record: Device = {
    mac: found.mac,
    name,
    model: found.model ?? existing?.model ?? null,
    location: existing?.location ?? '',
    ip: found.ip,
    lastSeen: Date.now(),
  };
  const rest = loadDevices()
    .filter((d) => d.mac !== found.mac)
    .map((d) => (d.ip === found.ip ? { ...d, ip: null } : d));
  save([...rest, record]);
}

export function rememberDevice(ip: string, info: Record<string, string>): void {
  const mac = macFrom(info);
  if (!mac) return;
  upsertDevice({
    mac,
    ip,
    name: info['user-device-name'] || info['friendly-device-name'] || null,
    model: info['model-name'] || null,
  });
}

export function updateDevice(mac: string, patch: { name?: string; location?: string }): void {
  save(loadDevices().map((d) => (d.mac === mac ? { ...d, ...patch } : d)));
}

export function forgetDevice(mac: string): void {
  save(loadDevices().filter((d) => d.mac !== mac));
}

/** Merge backend device rows into the store: backend wins name/location/model, phone keeps ip/lastSeen. */
export function mergeRemoteDevices(remote: { mac: string; name: string | null; location: string | null; model: string | null }[]): void {
  const local = loadDevices();
  const remoteByMac = new Map(remote.map((r) => [r.mac, r]));
  const merged = local.map((d) => {
    const r = remoteByMac.get(d.mac);
    if (!r) return d;
    return { ...d, name: r.name ?? d.name, location: r.location ?? d.location, model: r.model ?? d.model };
  });
  for (const r of remote) {
    if (!merged.some((d) => d.mac === r.mac)) {
      merged.push({ mac: r.mac, name: r.name ?? '', model: r.model ?? null, location: r.location ?? '', ip: null, lastSeen: 0 });
    }
  }
  save(merged);
}

/** Known devices grouped by location label; unlabelled ones under "Unknown". */
export function groupByLocation(devices: Device[]): { location: string; devices: Device[] }[] {
  const groups = new Map<string, Device[]>();
  for (const d of devices) {
    const key = d.location || 'Unknown';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key)!.push(d);
  }
  return [...groups.entries()].map(([location, devices]) => ({ location, devices }));
}
