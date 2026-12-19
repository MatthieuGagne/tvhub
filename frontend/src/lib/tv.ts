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

export type TvStatus = 'connected' | 'unreachable' | 'control_disabled' | 'not_set';

const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));
const POLL_MS = 2000;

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
    await withTv((r) => r.deviceInfo());
    return 'connected';
  } catch (e) {
    if (e instanceof RokuControlDisabled) return 'control_disabled';
    if (e instanceof RokuError) return 'unreachable';
    return 'unreachable';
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
      const [app, media, ctx] = await Promise.all([r.activeApp(), r.mediaPlayer(), api.remoteContext()]);
      const session = ctx.open_session;
      const film =
        app && session && session.channel_id === app.id
          ? { session_id: session.session_id, title: session.title, poster_url: session.poster_url }
          : null;
      return {
        app: app ? { id: app.id, name: app.name } : null,
        state: media.state,
        position_s: media.position_s,
        duration_s: media.duration_s,
        film,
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
};
