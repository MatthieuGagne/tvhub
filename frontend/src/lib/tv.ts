import {
  api,
  type EcpAction,
  type NowPlaying,
  type Plan,
  type RemoteApp,
  type Session,
  type TouTvKind,
  type TvState,
} from './api';
import { deviceAt, rememberDevice } from './devices';
import { discover, type FoundTv } from './discovery';
import { runAction, verify } from './launch';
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

function roku(): RokuClient {
  const { tvIp } = loadSettings();
  if (!tvIp) throw new RokuUnreachable('no TV chosen');
  return new RokuClient(tvIp, nativeHttp);
}

/** One automatic re-discovery and one retry when the cached IP stops answering (spec §6). */
async function withTv<T>(fn: (r: RokuClient) => Promise<T>): Promise<T> {
  try {
    return await fn(roku());
  } catch (e) {
    if (!(e instanceof RokuUnreachable)) throw e;
    const found = await discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: loadSettings().tvIp });
    const same = found.find((t) => t.name === loadSettings().tvName) ?? (found.length === 1 ? found[0] : undefined);
    if (!same) throw e;
    saveSettings({ tvIp: same.ip, tvName: same.name });
    return fn(roku());
  }
}

const iconCache = new Map<string, Promise<string>>();

async function browserPlay(filmId: number, plan: Plan, onSession: (s: Session) => void): Promise<void> {
  const { session_id } = await api.play(filmId, plan);
  let session = await api.session(session_id);
  onSession(session);
  while (session.launch_check === 'pending') {
    await sleep(POLL_MS);
    session = await api.session(session_id);
    onSession(session);
  }
}

async function nativePlay(
  filmId: number,
  plan: Plan,
  onSession: (s: Session) => void,
): Promise<void> {
  const res = await api.play(filmId, plan); // session is recorded server-side first
  onSession(await api.session(res.session_id));
  if (!res.action) return; // direct-mode backend already launched
  let check = { ok: false, position_s: null as number | null, duration_s: null as number | null };
  try {
    await withTv((r) => runAction(r, res.action as EcpAction, sleep));
    check = await verify(roku(), res.action.channel_id, sleep);
  } finally {
    onSession(await api.launchCheck(res.session_id, { ...check, link_source: res.plan.link_source ?? null }));
  }
}

function mapBrowserStatus(state: TvState): TvStatus {
  return state === 'remote' ? 'unreachable' : state;
}

async function nativeStatus(): Promise<TvStatus> {
  if (!loadSettings().tvIp) return 'not_set';
  try {
    const info = await withTv((r) => r.deviceInfo());
    try {
      rememberDevice(loadSettings().tvIp as string, info); // withTv may have moved tvIp
    } catch {
      /* the device store is a cache */
    }
    // Screen off but network up ("Fast TV Start"): DisplayOff or Ready. Older firmware omits power-mode.
    const mode = info['power-mode'];
    return mode && mode !== 'PowerOn' ? 'standby' : 'connected';
  } catch (e) {
    if (e instanceof RokuControlDisabled) return 'control_disabled';
    const { tvIp } = loadSettings();
    return tvIp && deviceAt(tvIp) ? 'standby' : 'unreachable';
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
    return isNative() ? nativePlay(filmId, plan, onSession) : browserPlay(filmId, plan, onSession);
  },

  async toutvLaunch(kind: TouTvKind, slug: string): Promise<void> {
    if (!isNative()) {
      await api.toutvLaunch(kind, slug);
      return;
    }
    const res = await api.toutvLaunch(kind, slug);
    if (res.action) await withTv((c) => runAction(c, res.action as EcpAction, sleep));
  },

  find(): Promise<FoundTv[]> {
    if (!isNative()) return Promise.resolve([]);
    return discover({ http: nativeHttp, mdns: zeroconfMdns, cachedIp: loadSettings().tvIp });
  },

  choose(found: FoundTv): void {
    saveSettings({ tvIp: found.ip, tvName: found.name });
  },

  /** Android app: turn the screen on; when the TV's network is asleep too, Wake-on-LAN first (#71). */
  async wake(): Promise<void> {
    try {
      await roku().deviceInfo();
      await roku().keypress('PowerOn'); // screen off, network up: no WoL needed
      return;
    } catch (e) {
      if (!(e instanceof RokuUnreachable)) throw e;
    }
    const { tvIp } = loadSettings();
    const device = tvIp ? deviceAt(tvIp) : undefined;
    if (!tvIp || !device) throw new RokuUnreachable('TV MAC unknown: connect to the TV once while it is on');
    await sendWake(device.mac, tvIp);
    const r = roku();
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
