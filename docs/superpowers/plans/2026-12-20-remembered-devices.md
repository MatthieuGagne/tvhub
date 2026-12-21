# Remembered Devices Across Networks (#73) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persist every Roku TV tvhub has seen (keyed by MAC, IP as a cache), let the user label each by location, pick a saved device, and rename/forget it.

**Architecture:** `devices.ts` becomes the single device store (one record per MAC; recycled IPs mark the older record's IP stale instead of deleting it). `settings.ts` swaps `tvIp`/`tvName` for `tvMac`; `tv.ts` resolves the current device's IP from the store by MAC, re-discovering when it goes stale. `Settings.svelte` turns into a device manager with a one-time location prompt on first sight of a new MAC.

**Tech Stack:** Svelte 5 (runes), TypeScript, Vitest + happy-dom, Capacitor (native HTTP + WoL plugin). All state in `localStorage`.

**Spec:** `docs/superpowers/specs/2026-12-20-remembered-devices-design.md`

## Global Constraints

- MAC is device identity: lowercase, colon-separated, from `wifi-mac`/`ethernet-mac` of `<device-info>`.
- No backend changes; no new npm dependencies.
- Tests: `cd frontend && npx vitest run <file>` (or `npm test` for all). Typecheck: `npm run check` (svelte-check).
- Follow the existing pattern: pure functions in `src/lib/*.ts` with a co-located `*.test.ts`; thin Svelte components.
- Device `name` is written only while empty (first sight); re-discovery never overwrites a non-empty name.

---

## File Structure

| File | Change | Responsibility |
|---|---|---|
| `frontend/src/lib/devices.ts` | rewrite | Device store: type, upsert/stale-IP, lookups, update/forget, grouping |
| `frontend/src/lib/devices.test.ts` | rewrite | store semantics |
| `frontend/src/lib/discovery.ts` | edit | `confirm` returns `model` + `mac`; `FoundTv` grows them |
| `frontend/src/lib/discovery.test.ts` | edit | updated assertions + MAC test |
| `frontend/src/lib/settings.ts` | rewrite | `tvMac` handle + legacy `tvIp` migration |
| `frontend/src/lib/settings.test.ts` | edit | migration tests |
| `frontend/src/lib/tv.ts` | rewrite (parts) | resolve by MAC, `choose`/`select`/`forget`/`statusOf`, `wake` |
| `frontend/src/lib/tv.test.ts` | edit | new `setTv` helper + updated/added tests |
| `frontend/src/lib/Settings.svelte` | rewrite (TV card) | device manager UI + location prompt |

Tasks are ordered so the suite stays green after each one. Task 1 keeps the existing `deviceAt` export (it is still used by `tv.ts`); Task 3 removes it once `tv.ts` is rewritten.

---

### Task 1: Device store (`devices.ts`)

**Files:**
- Rewrite: `frontend/src/lib/devices.ts`
- Rewrite: `frontend/src/lib/devices.test.ts`

**Interfaces:**
- Consumes: nothing new (localStorage only).
- Produces:
  - `type Device = { mac: string; name: string; model: string | null; location: string; ip: string | null; lastSeen: number }`
  - `loadDevices(): Device[]`
  - `deviceByMac(mac: string): Device | undefined`
  - `upsertDevice(found: { mac: string; ip: string; name: string | null; model: string | null }): void`
  - `rememberDevice(ip: string, info: Record<string, string>): void` (unchanged signature)
  - `updateDevice(mac: string, patch: { name?: string; location?: string }): void`
  - `forgetDevice(mac: string): void`
  - `groupByLocation(devices: Device[]): { location: string; devices: Device[] }[]`
  - `macFrom(info: Record<string, string>): string | null` (unchanged)
  - `deviceAt(ip: string): Device | undefined` — kept for now (still imported by `tv.ts`); **removed in Task 3**.

- [ ] **Step 1: Replace `devices.ts`**

```ts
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

/** Temporary — removed in Task 3 once `tv.ts` stops using it. */
export function deviceAt(ip: string): Device | undefined {
  return loadDevices().find((d) => d.ip === ip);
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
```

- [ ] **Step 2: Replace `devices.test.ts`**

```ts
import { beforeEach, describe, expect, it } from 'vitest';
import {
  deviceByMac, forgetDevice, groupByLocation, loadDevices, macFrom,
  rememberDevice, updateDevice,
} from './devices';

const info = (over: Record<string, string> = {}) => ({
  'network-type': 'wifi', 'wifi-mac': 'D8:31:34:AA:BB:CC', 'user-device-name': 'Salon', ...over,
});

beforeEach(() => localStorage.clear());

describe('devices', () => {
  it('reads the MAC of the active network, normalized', () => {
    expect(macFrom(info())).toBe('d8:31:34:aa:bb:cc');
    expect(macFrom({ 'network-type': 'ethernet', 'ethernet-mac': '00-11-22-33-44-55', 'wifi-mac': 'd8:31:34:aa:bb:cc' })).toBe('00:11:22:33:44:55');
    expect(macFrom({ 'wifi-mac': 'd8:31:34:aa:bb:cc' })).toBe('d8:31:34:aa:bb:cc');
    expect(macFrom({ 'wifi-mac': 'garbage' })).toBeNull();
    expect(macFrom({})).toBeNull();
  });

  it('upserts one record per MAC and follows IP changes', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.70', info());
    expect(loadDevices()).toHaveLength(1);
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: '192.168.1.70', name: 'Salon' });
  });

  it('marks a recycled IP stale instead of deleting the older device', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.66', info({ 'wifi-mac': 'aa:bb:cc:dd:ee:ff', 'user-device-name': 'Chambre' }));
    expect(loadDevices()).toHaveLength(2);
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: null, name: 'Salon' });
    expect(deviceByMac('aa:bb:cc:dd:ee:ff')).toMatchObject({ ip: '192.168.1.66', name: 'Chambre' });
  });

  it('keeps a user-set name across re-discovery', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon principal' });
    rememberDevice('192.168.1.66', info({ 'user-device-name': 'New name' }));
    expect(deviceByMac('d8:31:34:aa:bb:cc')?.name).toBe('Salon principal');
  });

  it('ignores device-info without a MAC', () => {
    rememberDevice('192.168.1.66', { 'user-device-name': 'Salon' });
    expect(loadDevices()).toEqual([]);
  });

  it('survives a corrupt store', () => {
    localStorage.setItem('tvhub.devices', '{not json');
    expect(loadDevices()).toEqual([]);
  });

  it('maps legacy records and skips non-device elements', () => {
    localStorage.setItem('tvhub.devices', JSON.stringify([
      null, 1, { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: null, lastSeen: 1 },
    ]));
    const devices = loadDevices();
    expect(devices).toHaveLength(1);
    expect(devices[0]).toMatchObject({
      mac: 'd8:31:34:aa:bb:cc', name: '', model: null, location: '', ip: '192.168.1.66', lastSeen: 1,
    });
  });

  it('updates name and location', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home' });
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Salon', location: 'Home' });
  });

  it('forgets a device', () => {
    rememberDevice('192.168.1.66', info());
    forgetDevice('d8:31:34:aa:bb:cc');
    expect(loadDevices()).toEqual([]);
  });

  it('groups by location, unlabelled under Unknown', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.67', info({ 'wifi-mac': 'aa:bb:cc:dd:ee:ff', 'user-device-name': 'Chambre' }));
    updateDevice('d8:31:34:aa:bb:cc', { location: 'Home' });
    updateDevice('aa:bb:cc:dd:ee:ff', { location: "Mom's Home" });
    const groups = groupByLocation(loadDevices());
    expect(groups.map((g) => g.location).sort()).toEqual(['Home', "Mom's Home"]);
    expect(groups.find((g) => g.location === 'Home')?.devices.map((d) => d.name)).toEqual(['Salon']);
  });
});
```

- [ ] **Step 3: Run the device tests**

Run: `cd frontend && npx vitest run src/lib/devices.test.ts`
Expected: PASS (10 tests).

- [ ] **Step 4: Run the full suite to confirm nothing else broke**

Run: `cd frontend && npm test`
Expected: PASS. (`tv.ts` still imports `deviceAt` and `rememberDevice`, both still exported.)

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/devices.ts frontend/src/lib/devices.test.ts
git commit -m "feat: device store keyed by MAC with stale-IP handling (#73)"
```

---

### Task 2: Discovery returns model and MAC (`discovery.ts`)

**Files:**
- Modify: `frontend/src/lib/discovery.ts`
- Modify: `frontend/src/lib/discovery.test.ts`

**Interfaces:**
- Consumes: `macFrom` from `./devices` (Task 1).
- Produces: `type FoundTv = { ip: string; name: string; model: string | null; mac: string | null }`; `confirm(ip, http)` returns the same shape.

- [ ] **Step 1: Edit `discovery.ts`**

Add the import at the top (after the existing `./roku` import):

```ts
import { macFrom } from './devices';
```

Change the `FoundTv` type:

```ts
export type FoundTv = { ip: string; name: string; model: string | null; mac: string | null };
```

Replace `confirm`:

```ts
export async function confirm(ip: string, http: Http): Promise<FoundTv | null> {
  try {
    const res = await http.get(`http://${ip}:${ECP_PORT}/query/device-info`, PROBE_TIMEOUT_MS);
    if (res.status !== 200 || !res.text.includes('<device-info')) return null;
    const doc = new DOMParser().parseFromString(res.text, 'application/xml');
    const pick = (t: string) => doc.getElementsByTagName(t)[0]?.textContent?.trim();
    const info = Object.fromEntries(
      [...doc.getElementsByTagName('device-info')[0].children].map((c) => [c.tagName, c.textContent ?? '']),
    );
    return {
      ip,
      name: pick('user-device-name') || pick('friendly-device-name') || pick('model-name') || ip,
      model: pick('model-name') || null,
      mac: macFrom(info),
    };
  } catch {
    return null;
  }
}
```

- [ ] **Step 2: Update `discovery.test.ts`**

Replace the `confirm`-related tests and the two `discover` `toEqual` assertions:

```ts
  it('confirm returns name, model and MAC', async () => {
    const h: Http = {
      get: async () => ({ status: 200, text: '<device-info><network-type>wifi</network-type><wifi-mac>d8:31:34:aa:bb:cc</wifi-mac><model-name>Sharp Roku TV</model-name></device-info>' }),
      post: async () => ({ status: 200, text: '' }),
      getDataUrl: async () => '',
    };
    expect(await confirm('10.0.0.2', h)).toEqual({ ip: '10.0.0.2', name: 'Sharp Roku TV', model: 'Sharp Roku TV', mac: 'd8:31:34:aa:bb:cc' });
  });

  it('confirm falls back to the IP when there is no name or model', async () => {
    const h: Http = {
      get: async () => ({ status: 200, text: '<device-info><wifi-mac>d8:31:34:aa:bb:cc</wifi-mac></device-info>' }),
      post: async () => ({ status: 200, text: '' }),
      getDataUrl: async () => '',
    };
    expect(await confirm('10.0.0.2', h)).toEqual({ ip: '10.0.0.2', name: '10.0.0.2', model: null, mac: 'd8:31:34:aa:bb:cc' });
  });
```

In "mDNS hit confirmed by device-info", change the assertion to:

```ts
    expect(found).toEqual([{ ip: '192.168.1.66', name: 'Salon', model: null, mac: null }]);
```

In "mDNS service that is not a Roku on 8060 is dropped, then scan finds it", change the assertion to:

```ts
    expect(found).toEqual([{ ip: '192.168.1.70', name: 'Chambre', model: null, mac: null }]);
```

(The "scan starts with cached subnet and returns several TVs" test maps by `name` only — unchanged. The "confirm rejects non-Roku device-info" test is unchanged.)

- [ ] **Step 3: Run the discovery tests**

Run: `cd frontend && npx vitest run src/lib/discovery.test.ts`
Expected: PASS.

- [ ] **Step 4: Run the full suite**

Run: `cd frontend && npm test`
Expected: PASS. (`Settings.svelte` reads only `f.ip`/`f.name`; the `tv.test.ts` discover mock returns untyped objects, so no type or runtime break.)

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/discovery.ts frontend/src/lib/discovery.test.ts
git commit -m "feat: discovery returns device model and MAC (#73)"
```

---

### Task 3: MAC becomes the selection handle (`settings.ts`, `tv.ts`)

**Files:**
- Rewrite: `frontend/src/lib/settings.ts`
- Rewrite (changed parts): `frontend/src/lib/tv.ts`
- Modify: `frontend/src/lib/devices.ts` (remove `deviceAt`)
- Modify: `frontend/src/lib/settings.test.ts` (add migration tests)
- Modify: `frontend/src/lib/tv.test.ts` (helper + affected tests)

**Interfaces:**
- Consumes: `deviceByMac`, `forgetDevice`, `rememberDevice`, `upsertDevice`, `Device` from `./devices`; `FoundTv` from `./discovery`.
- Produces:
  - `type Settings = { baseUrl: string; token: string; tvMac: string | null }`
  - `tv.choose(found: FoundTv): void` — upserts + writes `tvMac`.
  - `tv.select(mac: string): void` — writes `tvMac` (pick a saved device).
  - `tv.forget(mac: string): void` — forgets + clears selection if current.
  - `tv.statusOf(device: Device): Promise<'online' | 'standby' | 'unreachable'>`.

- [ ] **Step 1: Replace `settings.ts`**

```ts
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
```

- [ ] **Step 2: Edit `tv.ts` — imports**

Change the devices import:

```ts
import { deviceAt, rememberDevice } from './devices';
```

to:

```ts
import { deviceByMac, forgetDevice, rememberDevice, upsertDevice, type Device } from './devices';
```

- [ ] **Step 3: Edit `tv.ts` — replace `roku()` and `withTv`**

Replace the current `roku()` function and `withTv` with:

```ts
function currentDevice(): Device | undefined {
  const { tvMac } = loadSettings();
  return tvMac ? deviceByMac(tvMac) : undefined;
}

function roku(ip: string): RokuClient {
  return new RokuClient(ip, nativeHttp);
}

/** Resolve the selected device's current IP, discovering once if it isn't known. */
async function resolveIp(): Promise<string> {
  const device = currentDevice();
  if (device?.ip) return device.ip;
  const { tvMac } = loadSettings();
  if (!tvMac) throw new RokuUnreachable('no TV chosen');
  const found = await discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: device?.ip ?? null });
  const same = found.find((t) => t.mac === tvMac) ?? (found.length === 1 ? found[0] : undefined);
  if (!same) throw new RokuUnreachable('TV not found on this network');
  upsertDevice({ mac: same.mac ?? tvMac, ip: same.ip, name: same.name, model: same.model });
  return same.ip;
}

/** One automatic re-discovery and one retry when the cached IP stops answering (spec §6). */
async function withTv<T>(fn: (r: RokuClient) => Promise<T>): Promise<T> {
  const ip = await resolveIp();
  try {
    return await fn(roku(ip));
  } catch (e) {
    if (!(e instanceof RokuUnreachable)) throw e;
    const found = await discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: ip });
    const { tvMac } = loadSettings();
    const same = found.find((t) => t.mac === tvMac) ?? (found.length === 1 ? found[0] : undefined);
    if (!same) throw e;
    upsertDevice({ mac: same.mac ?? tvMac, ip: same.ip, name: same.name, model: same.model });
    return fn(roku(same.ip));
  }
}
```

- [ ] **Step 4: Edit `tv.ts` — `nativeStatus`**

Replace `nativeStatus` with:

```ts
async function nativeStatus(): Promise<TvStatus> {
  if (!currentDevice()) return 'not_set';
  try {
    const info = await withTv((r) => r.deviceInfo());
    const ip = currentDevice()?.ip;
    try {
      if (ip) rememberDevice(ip, info);
    } catch {
      /* the device store is a cache */
    }
    const mode = info['power-mode'];
    return mode && mode !== 'PowerOn' ? 'standby' : 'connected';
  } catch (e) {
    if (e instanceof RokuControlDisabled) return 'control_disabled';
    return 'standby'; // a known device with a MAC: unreachable means standby (wakeable)
  }
}
```

- [ ] **Step 5: Edit `tv.ts` — `nativePlay` verify line**

Replace:

```ts
    check = await verify(roku(), res.action.channel_id, sleep);
```

with:

```ts
    check = await withTv((r) => verify(r, res.action.channel_id, sleep));
```

- [ ] **Step 6: Edit `tv.ts` — `find`, `choose`, and new methods**

Replace the `find` and `choose` members of the `tv` object, and add `select`, `forget`, `statusOf` right after `choose`:

```ts
  find(): Promise<FoundTv[]> {
    if (!isNative()) return Promise.resolve([]);
    return discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: currentDevice()?.ip ?? null });
  },

  choose(found: FoundTv): void {
    if (!found.mac) return;
    upsertDevice({ mac: found.mac, ip: found.ip, name: found.name, model: found.model });
    saveSettings({ tvMac: found.mac });
  },

  select(mac: string): void {
    saveSettings({ tvMac: mac });
  },

  forget(mac: string): void {
    forgetDevice(mac);
    if (loadSettings().tvMac === mac) saveSettings({ tvMac: null });
  },

  async statusOf(device: Device): Promise<'online' | 'standby' | 'unreachable'> {
    if (!device.ip) return 'unreachable';
    try {
      const info = await roku(device.ip).deviceInfo();
      const mode = info['power-mode'];
      return mode && mode !== 'PowerOn' ? 'standby' : 'online';
    } catch (e) {
      if (e instanceof RokuControlDisabled) return 'online';
      return 'unreachable';
    }
  },
```

- [ ] **Step 7: Edit `tv.ts` — `wake`**

Replace `wake` with:

```ts
  /** Android app: turn the screen on; when the TV's network is asleep too, Wake-on-LAN first (#71). */
  async wake(): Promise<void> {
    const device = currentDevice();
    if (!device) throw new RokuUnreachable('no TV chosen');
    try {
      const r = roku(await resolveIp());
      await r.deviceInfo();
      await r.keypress('PowerOn'); // screen off, network up: no WoL needed
      return;
    } catch (e) {
      if (!(e instanceof RokuUnreachable)) throw e;
    }
    if (!device.ip) throw new RokuUnreachable('TV IP unknown: connect to the TV once while it is on');
    await sendWake(device.mac, device.ip);
    const r = roku(device.ip);
    for (const end = Date.now() + WAKE_TIMEOUT_MS; Date.now() < end; await sleep(WAKE_POLL_MS)) {
      try {
        await r.deviceInfo();
        await r.keypress('PowerOn');
        return;
      } catch (e) {
        if (!(e instanceof RokuUnreachable)) throw e;
      }
    }
    throw new RokuUnreachable('TV did not wake up');
  },
```

- [ ] **Step 8: Remove `deviceAt` from `devices.ts`**

Delete the `deviceAt` function (and its `/** Temporary … */` comment) added in Task 1.

- [ ] **Step 9: Add migration tests to `settings.test.ts`**

Add `loadDevices`/`rememberDevice` imports at the top:

```ts
import { rememberDevice } from './devices';
```

Add the following tests inside the existing `describe('settings token saving', …)` block (or a new `describe`):

```ts
  it('migrates a legacy tvIp to tvMac via the device store', () => {
    localStorage.setItem('tvhub.devices', JSON.stringify([
      { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: 'Salon', lastSeen: 1 },
    ]));
    localStorage.setItem('tvhub.settings', JSON.stringify({ baseUrl: 'https://x', token: 't', tvIp: '192.168.1.66', tvName: 'Salon' }));
    expect(loadSettings()).toEqual({ baseUrl: 'https://x', token: 't', tvMac: 'd8:31:34:aa:bb:cc' });
  });

  it('leaves tvMac null when a legacy tvIp has no device record', () => {
    localStorage.setItem('tvhub.settings', JSON.stringify({ baseUrl: '', token: '', tvIp: '192.168.1.99', tvName: 'Salon' }));
    expect(loadSettings().tvMac).toBeNull();
  });
```

- [ ] **Step 10: Update `tv.test.ts`**

Add the devices import next to the other imports (top of file):

```ts
import { upsertDevice } from './devices';
```

Replace the `setTv` helper:

```ts
function setTv(ip = '192.168.1.66', name = 'Salon') {
  upsertDevice({ mac: 'd8:31:34:aa:bb:cc', ip, name, model: null });
  saveSettings({ tvMac: 'd8:31:34:aa:bb:cc' });
}
```

Update these tests:

1. **"press re-discovers once when the cached IP stops answering"** — change the mock result and the final assertion:

```ts
    discoverMock.mockResolvedValue([{ ip: '192.168.1.66', name: 'Salon', model: null, mac: 'd8:31:34:aa:bb:cc' }]);
    await tv.press('Home');
    expect(discoverMock).toHaveBeenCalledOnce();
    expect(discoverMock.mock.calls[0][0]).toMatchObject({ cachedIp: '192.168.1.99' });
    expect(httpMock.post.mock.calls.map((c) => c[0])).toEqual([
      'http://192.168.1.99:8060/keypress/Home',
      'http://192.168.1.66:8060/keypress/Home',
    ]);
    expect(loadSettings()).toMatchObject({ tvMac: 'd8:31:34:aa:bb:cc' });
```

2. **"choose stores the TV in settings"** — replace with:

```ts
  it('choose upserts the device and stores its MAC in settings', () => {
    tv.choose({ ip: '192.168.1.66', name: 'Sharp Roku TV', model: 'Sharp Roku TV', mac: 'd8:31:34:aa:bb:cc' });
    expect(loadSettings()).toMatchObject({ tvMac: 'd8:31:34:aa:bb:cc' });
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: '192.168.1.66', name: 'Sharp Roku TV' });
  });
```

(Add `import { deviceByMac } from './devices';` alongside the `upsertDevice` import, or assert via `upsertDevice`-independent `loadDevices`.) Use:

```ts
import { deviceByMac, upsertDevice } from './devices';
```

3. **Delete** the test `it('status stays unreachable when the MAC was never seen', …)` — the state it exercised no longer exists.

4. **Rename + replace** `it('wake refuses without a remembered MAC', …)` with:

```ts
  it('wake refuses when no TV is selected', async () => {
    await expect(tv.wake()).rejects.toBeInstanceOf(RokuUnreachable);
    expect(wolMock.sendWake).not.toHaveBeenCalled();
  });
```

5. Rename `it('wake turns a screen-off TV on without WoL or a saved MAC', …)` to `'wake turns a screen-off TV on without WoL'` (its body is unchanged).

6. Add a `statusOf` test at the end of the native `describe` block:

```ts
  it('statusOf reports online / standby / unreachable for any device', async () => {
    upsertDevice({ mac: 'aa:bb:cc:dd:ee:ff', ip: '10.0.0.5', name: 'Chambre', model: null });
    httpMock.get.mockResolvedValueOnce({ status: 200, text: '<device-info><power-mode>DisplayOff</power-mode></device-info>' });
    expect(await tv.statusOf({ mac: 'aa:bb:cc:dd:ee:ff', ip: '10.0.0.5', name: 'Chambre', model: null, location: '', lastSeen: 0 })).toBe('standby');

    httpMock.get.mockResolvedValueOnce({ status: 200, text: '<device-info><power-mode>PowerOn</power-mode></device-info>' });
    expect(await tv.statusOf({ mac: 'aa:bb:cc:dd:ee:ff', ip: '10.0.0.5', name: 'Chambre', model: null, location: '', lastSeen: 0 })).toBe('online');

    httpMock.get.mockRejectedValueOnce(new Error('timeout'));
    expect(await tv.statusOf({ mac: 'aa:bb:cc:dd:ee:ff', ip: '10.0.0.5', name: 'Chambre', model: null, location: '', lastSeen: 0 })).toBe('unreachable');

    expect(await tv.statusOf({ mac: 'aa:bb:cc:dd:ee:ff', ip: null, name: 'Chambre', model: null, location: '', lastSeen: 0 })).toBe('unreachable');
  });
```

- [ ] **Step 11: Run the affected tests**

Run: `cd frontend && npx vitest run src/lib/settings.test.ts src/lib/tv.test.ts`
Expected: PASS.

- [ ] **Step 12: Run the full suite + typecheck**

Run: `cd frontend && npm test && npm run check`
Expected: PASS. (`devices.test.ts` no longer imports `deviceAt`; `tv.ts` no longer imports it either.)

- [ ] **Step 13: Commit**

```bash
git add frontend/src/lib/settings.ts frontend/src/lib/tv.ts frontend/src/lib/devices.ts \
        frontend/src/lib/settings.test.ts frontend/src/lib/tv.test.ts
git commit -m "feat: MAC is the selected-device handle; select/forget/statusOf (#73)"
```

---

### Task 4: Device manager UI (`Settings.svelte`)

**Files:**
- Rewrite the TV card region of `frontend/src/lib/Settings.svelte`.

**Interfaces:**
- Consumes: `loadDevices`, `deviceByMac`, `updateDevice`, `groupByLocation`, `Device` from `./devices`; `tv` (`choose`, `select`, `forget`, `statusOf`, `find`, `status`), `loadSettings` from `./settings`, `confirm`/`FoundTv` from `./discovery`.
- Produces: the Settings "TV" card — current device, known-devices list grouped by location, Find/Manual flows, location prompt on new MAC, Edit/Forget.

- [ ] **Step 1: Replace the `<script>` block's TV-related state and handlers**

Replace the current imports with:

```ts
  import { onMount } from 'svelte';
  import { api, describe } from './api';
  import { confirm, type FoundTv } from './discovery';
  import { deviceByMac, groupByLocation, loadDevices, updateDevice, type Device } from './devices';
  import { nativeHttp } from './nativeHttp';
  import { isNative } from './platform';
  import { loadSettings, resolveToken, saveSettings } from './settings';
  import { tv } from './tv';
```

Replace the TV state block (from `let currentTv = …` through `let manualBusy = …`) with:

```ts
  let currentTv = $state<Device | null>(null);
  let known = $state<Device[]>([]);
  let statuses = $state<Record<string, 'online' | 'standby' | 'unreachable'>>({});
  let finding = $state(false);
  let found = $state<FoundTv[]>([]);
  let selectedIp = $state<string | null>(null);
  let tvNote = $state<string | null>(null);
  let manualIp = $state('');
  let manualBusy = $state(false);
  let prompting = $state<FoundTv | null>(null);
  let locationInput = $state('');
  let editing = $state<Device | null>(null);
  let editName = $state('');
  let editLocation = $state('');

  function refresh() {
    known = loadDevices();
    const mac = loadSettings().tvMac;
    currentTv = mac ? deviceByMac(mac) ?? null : null;
  }

  function pick(f: FoundTv) {
    const isNew = f.mac ? !deviceByMac(f.mac) : false;
    tv.choose(f);
    found = [];
    selectedIp = null;
    refresh();
    if (isNew) {
      prompting = f;
      locationInput = '';
    } else {
      tvNote = `TV set to ${f.name} (${f.ip}).`;
      onSaved();
    }
  }

  async function findTv() {
    if (finding) return;
    finding = true;
    tvNote = null;
    found = [];
    selectedIp = null;
    try {
      const results = await tv.find();
      if (results.length === 0) {
        tvNote = 'No TV found. Check that the TV is on and on the same Wi-Fi.';
      } else if (results.length === 1) {
        pick(results[0]);
      } else {
        found = results;
        selectedIp = results[0].ip;
      }
    } catch (e) {
      tvNote = describe(e);
    } finally {
      finding = false;
    }
  }

  function chooseSelected() {
    const f = found.find((t) => t.ip === selectedIp);
    if (f) pick(f);
  }

  async function saveManual(event: SubmitEvent) {
    event.preventDefault();
    const ip = manualIp.trim();
    if (!ip) return;
    manualBusy = true;
    tvNote = null;
    try {
      const f = await confirm(ip, nativeHttp);
      if (!f) {
        tvNote = `No TV answered at ${ip}.`;
        return;
      }
      pick(f);
      manualIp = '';
    } finally {
      manualBusy = false;
    }
  }

  function saveLocation(event: SubmitEvent) {
    event.preventDefault();
    if (prompting?.mac) updateDevice(prompting.mac, { location: locationInput.trim() });
    prompting = null;
    locationInput = '';
    refresh();
    tvNote = 'TV set.';
    onSaved();
  }

  function use(d: Device) {
    tv.select(d.mac);
    refresh();
    tvNote = `TV set to ${d.name}.`;
    onSaved();
  }

  function startEdit(d: Device) {
    editing = d;
    editName = d.name;
    editLocation = d.location;
  }

  function saveEdit(event: SubmitEvent) {
    event.preventDefault();
    if (editing) updateDevice(editing.mac, { name: editName.trim(), location: editLocation.trim() });
    editing = null;
    refresh();
  }

  function forget(d: Device) {
    tv.forget(d.mac);
    refresh();
  }

  async function probeStatuses() {
    const results = await Promise.all(known.map(async (d) => [d.mac, await tv.statusOf(d)] as const));
    statuses = Object.fromEntries(results);
  }

  onMount(() => {
    refresh();
    if (native && loadSettings().baseUrl) {
      if (!loadSettings().tvMac) void findTv();
      void probeStatuses();
    }
  });
```

Keep the existing `save` handler but change its two `!loadSettings().tvIp` guards to `!loadSettings().tvMac`:

```ts
      if (native && !loadSettings().tvMac) await findTv();
```

- [ ] **Step 2: Replace the TV card markup**

Replace everything from `{#if native}` through the matching `{/if}` (the whole `.tv` card) with:

```svelte
{#if native}
  <div class="card tv">
    <span class="muted">TV</span>
    {#if currentTv}
      <p class="current">
        <strong>{currentTv.name}</strong>
        <span class="muted">{currentTv.location || 'Unknown'} · {currentTv.ip ?? 'no IP'}</span>
      </p>
    {:else}
      <p class="muted">No TV selected yet.</p>
    {/if}

    <div class="row">
      <button type="button" class="primary" onclick={findTv} disabled={finding}>
        {finding ? 'Searching…' : 'Find TV'}
      </button>
      {#if finding}<span class="spinner" aria-label="Searching for TVs"></span>{/if}
    </div>

    {#if found.length > 1}
      <div role="radiogroup" aria-label="Found TVs">
        {#each found as t (t.ip)}
          <label class="choice">
            <input type="radio" name="tv" value={t.ip} bind:group={selectedIp} />
            <span>{t.name}</span>
            <span class="muted">{t.ip}</span>
          </label>
        {/each}
      </div>
      <button type="button" onclick={chooseSelected} disabled={!selectedIp}>Use this TV</button>
    {/if}

    {#if prompting}
      <form class="locate" onsubmit={saveLocation}>
        <span class="muted">Which network is this?</span>
        <input bind:value={locationInput} placeholder="e.g. Home, Mom's Home" />
        <div class="chips">
          {#each [...new Set(known.map((d) => d.location).filter(Boolean))] as loc (loc)}
            <button type="button" class="chip" onclick={() => (locationInput = loc)}>{loc}</button>
          {/each}
        </div>
        <div class="row">
          <button type="submit">Save</button>
          <button type="button" onclick={() => (prompting = null)}>Skip</button>
        </div>
      </form>
    {/if}

    {#if editing}
      <form class="locate" onsubmit={saveEdit}>
        <span class="muted">Edit device</span>
        <label>
          <span class="muted">Name</span>
          <input bind:value={editName} />
        </label>
        <label>
          <span class="muted">Location</span>
          <input bind:value={editLocation} />
        </label>
        <div class="row">
          <button type="submit">Save</button>
          <button type="button" onclick={() => (editing = null)}>Cancel</button>
        </div>
      </form>
    {/if}

    {#if known.length > 0}
      {#each groupByLocation(known) as group (group.location)}
        <p class="group">{group.location}</p>
        {#each group.devices as d (d.mac)}
          <div class="device">
            <span class="dot {statuses[d.mac] ?? ''}"></span>
            <span class="name">{d.name}</span>
            <span class="muted">{d.ip ?? 'no IP'}</span>
            <button type="button" onclick={() => use(d)}>Use</button>
            <button type="button" onclick={() => startEdit(d)}>Edit</button>
            <button type="button" onclick={() => forget(d)}>Forget</button>
          </div>
        {/each}
      {/each}
    {/if}

    <form class="manual" onsubmit={saveManual}>
      <label>
        <span class="muted">Manual IP</span>
        <input placeholder="192.168.1.66" inputmode="decimal" bind:value={manualIp} disabled={manualBusy} />
      </label>
      <button type="submit" disabled={manualBusy || !manualIp.trim()}>Save IP</button>
    </form>

    {#if tvNote}<p class="muted">{tvNote}</p>{/if}
  </div>
{/if}
```

- [ ] **Step 3: Extend the `<style>` block**

Add:

```css
  .group { margin: 0.4rem 0 0.2rem; font-weight: 600; }
  .device { display: flex; align-items: center; gap: 0.5rem; }
  .device .name { flex: 1; }
  .dot {
    width: 0.6rem;
    height: 0.6rem;
    border-radius: 50%;
    background: var(--muted, #888);
  }
  .dot.online { background: var(--success, #2e7d32); }
  .dot.standby { background: var(--warning, #b26a00); }
  .dot.unreachable { background: var(--error, #b3261e); }
  .chips { display: flex; flex-wrap: wrap; gap: 0.35rem; }
  .chip { padding: 0.2rem 0.55rem; }
  .locate { display: grid; gap: 0.5rem; }
  .locate .row { justify-content: flex-start; }
```

- [ ] **Step 4: Typecheck + run the suite**

Run: `cd frontend && npm run check && npm test`
Expected: PASS. The component compiles; no existing test references the changed markup.

- [ ] **Step 5: Manual smoke on the emulator (optional but recommended)**

Run `pwsh frontend/scripts/emulator.ps1` from the repo root, open Settings → TV, and confirm the known-devices list renders and Find TV still selects a device. (The field acceptance at two real networks is out of scope here.)

- [ ] **Step 6: Commit**

```bash
git add frontend/src/lib/Settings.svelte
git commit -m "feat: device manager UI with location prompt (#73)"
```

---

## Self-Review Notes

- **Spec coverage:** data model + recycled-IP (Task 1); MAC-as-handle selection + migration + `wake`/`status` (Task 3); discovery returns MAC (Task 2); location prompt + rename/forget + grouping + per-row status (Task 4). The "connect to a saved device whose IP went stale" path is Task 3's `resolveIp`/`withTv` (covered by the updated "press re-discovers" test and `statusOf`).
- **Type consistency:** `Device`, `FoundTv`, `Settings`, and `tv.*` signatures are identical across every task that names them.
- **No placeholders:** all code steps contain full source; no TBD/TODO.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-12-20-remembered-devices.md`. Two execution options:

1. **Subagent-Driven (recommended)** — fresh subagent per task, review between tasks.
2. **Inline Execution** — execute here with checkpoints.

Which approach?
