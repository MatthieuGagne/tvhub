import {
  api,
  type LaunchResult,
  type NowPlaying,
  type Plan,
  type RemoteApp,
  type Session,
  type TouTvKind,
  type TvState,
} from './api';
import { deviceByMac, forgetDevice, rememberDevice, upsertDevice, type Device } from './devices';
import { discover, type FoundTv } from './discovery';
import { runLaunch } from './launch';
import { zeroconfMdns } from './mdns';
import { nativeHttp } from './nativeHttp';
import { isNative } from './platform';
import {
  isRemoteKey,
  RokuClient,
  RokuControlDisabled,
  RokuError,
  RokuUnreachable,
} from './roku';
import { loadSettings, saveSettings } from './settings';
import { sendWake } from './wol';

export type TvStatus = 'connected' | 'standby' | 'unreachable' | 'control_disabled' | 'not_set';

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
const POLL_MS = 2000;
const WAKE_TIMEOUT_MS = 15_000; // the real TV answered ~8 s after WoL (#71)
const WAKE_POLL_MS = 1000;

function currentDevice(): Device | undefined {
  const { tvMac } = loadSettings();
  return tvMac ? deviceByMac(tvMac) : undefined;
}

function currentIp(): string | null {
  return currentDevice()?.ip ?? null;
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
  const same = found.find((t) => t.mac === tvMac) ?? (found.length === 1 && !found[0].mac ? found[0] : undefined);
  if (!same) throw new RokuUnreachable('TV not found on this network');
  upsertDevice({ mac: same.mac ?? tvMac, ip: same.ip, name: same.name, model: same.model });
  return same.ip;
}

/** One automatic re-discovery and one retry when the cached IP stops answering. */
async function withTv<T>(fn: (r: RokuClient) => Promise<T>): Promise<T> {
  const ip = await resolveIp();
  try {
    return await fn(roku(ip));
  } catch (e) {
    if (!(e instanceof RokuUnreachable)) throw e;
    const found = await discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: ip });
    const { tvMac } = loadSettings();
    if (!tvMac) throw e;
    const same = found.find((t) => t.mac === tvMac) ?? (found.length === 1 && !found[0].mac ? found[0] : undefined);
    if (!same) throw e;
    upsertDevice({ mac: same.mac ?? tvMac, ip: same.ip, name: same.name, model: same.model });
    return fn(roku(same.ip));
  }
}

const iconCache = new Map<string, Promise<string>>();

async function browserPlay(filmId: number, plan: Plan, onSession: (s: Session) => void): Promise<void> {
  const res = await api.play(filmId, plan);
  if (res.session_id == null) return;
  let session = await api.session(res.session_id);
  onSession(session);
  while (session.launch_check === 'pending') {
    await sleep(POLL_MS);
    session = await api.session(res.session_id);
    onSession(session);
  }
}

async function nativeLaunch(res: LaunchResult, onSession?: (s: Session) => void): Promise<void> {
  if (res.session_id != null && onSession) onSession(await api.session(res.session_id));
  if (!res.action) return; // direct-mode backend already launched
  let check = { ok: false, position_s: null as number | null, duration_s: null as number | null };
  try {
    check = (await withTv((r) => runLaunch(r, res, sleep))) ?? check;
  } finally {
    if (res.session_id != null) {
      const updated = await api.launchCheck(res.session_id, {
        ...check,
        link_source: res.plan.link_source ?? null,
      });
      onSession?.(updated);
    }
  }
}

/** A launch with no session to follow: the backend launches in the browser; the phone runs its ECP action. */
async function launchOnly(launch: Promise<LaunchResult>): Promise<void> {
  const res = await launch;
  if (isNative()) await nativeLaunch(res);
}

function mapBrowserStatus(state: TvState): TvStatus {
  return state === 'remote' ? 'unreachable' : state;
}

async function nativeStatus(): Promise<TvStatus> {
  if (!currentDevice()) return 'not_set';
  try {
    const info = await withTv((r) => r.deviceInfo());
    const ip = currentIp();
    try {
      if (ip) rememberDevice(ip, info);
    } catch {
      /* the device store is a cache */
    }
    const mode = info['power-mode'];
    return mode && mode !== 'PowerOn' ? 'standby' : 'connected';
  } catch (e) {
    if (e instanceof RokuControlDisabled) return 'control_disabled';
    return 'unreachable'; // probe failed: the TV is off-network or away; a screen-off TV still answers device-info
  }
}

export const tv = {
  async status(): Promise<TvStatus> {
    if (isNative()) return nativeStatus();
    return mapBrowserStatus((await api.health()).tv);
  },

  async press(key: string): Promise<void> {
    if (!isNative()) {
      await api.press(key);
      return;
    }
    if (!isRemoteKey(key)) throw new RokuError(`not a remote key: ${key}`);
    await withTv((r) => r.keypress(key));
  },

  async apps(): Promise<RemoteApp[]> {
    if (!isNative()) return api.remoteApps();
    const [apps, ctx] = await Promise.all([withTv((r) => r.apps()), api.remoteContext()]);
    const rank = new Map(ctx.subscribed_channels.map((channel, i) => [channel, i]));
    return [...apps]
      .sort((a, b) => (rank.get(a.id) ?? rank.size) - (rank.get(b.id) ?? rank.size))
      .map((a) => ({ id: a.id, name: a.name, subscribed: rank.has(a.id) }));
  },

  async installedApps(): Promise<{ id: string; name: string }[]> {
    if (!isNative()) return [];
    return withTv((r) => r.apps());
  },

  iconUrl(appId: string): Promise<string> {
    if (!isNative()) return Promise.resolve(api.appIconUrl(appId));
    let pending = iconCache.get(appId);
    if (!pending) {
      pending = withTv((r) => r.iconDataUrl(appId));
      iconCache.set(appId, pending);
      pending.catch(() => {
        if (iconCache.get(appId) === pending) iconCache.delete(appId);
      });
    }
    return pending;
  },

  async launchApp(appId: string): Promise<void> {
    if (!isNative()) {
      await api.launchApp(appId);
      return;
    }
    await withTv((r) => r.launch(appId));
  },

  async nowPlaying(): Promise<NowPlaying> {
    if (!isNative()) return api.nowPlaying();
    return withTv(async (r) => {
      const [app, media] = await Promise.all([r.activeApp(), r.mediaPlayer()]);
      return {
        app: app ? { id: app.id, name: app.name } : null,
        state: media.state,
        position_s: media.position_s,
        duration_s: media.duration_s,
      };
    });
  },

  play(filmId: number, plan: Plan, onSession: (s: Session) => void): Promise<void> {
    if (!isNative()) return browserPlay(filmId, plan, onSession);
    // session is recorded server-side first
    return api.play(filmId, plan).then((res) => nativeLaunch(res, onSession));
  },

  toutvLaunch: (kind: TouTvKind, slug: string) => launchOnly(api.toutvLaunch(kind, slug)),
  rentalLaunch: (serviceId: string, contentId: string | null) => launchOnly(api.rentalLaunch(serviceId, contentId)),
  youtubeLaunch: (videoId: string) => launchOnly(api.youtubeLaunch(videoId)),

  find(): Promise<FoundTv[]> {
    if (!isNative()) return Promise.resolve([]);
    return discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: currentIp() });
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

  /** Whether a TV with a cached MAC is selected, so `wake()` can send WoL. */
  canWake(): boolean {
    return !!currentDevice();
  },

  /** The chosen TV's cached IP, as last resolved by a poll; null before the first one. */
  currentIp: (): string | null => currentIp(),

  /** Turn the screen on: the browser asks the server; the phone does it locally (#71, #232). */
  async wake(): Promise<void> {
    if (!isNative()) {
      await api.wake();
      return;
    }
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
    const ip = currentIp();
    if (!ip) throw new RokuUnreachable('TV IP unknown: connect to the TV once while it is on');
    await sendWake(device.mac, ip);
    const r = roku(ip);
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
};
