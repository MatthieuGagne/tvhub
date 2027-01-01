import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RokuError, RokuUnreachable } from './roku';
import { deviceByMac, upsertDevice } from './devices';
import { loadSettings, saveSettings } from './settings';
import type { Plan, Session } from './api';

const isNativeMock = vi.hoisted(() => vi.fn<() => boolean>());
vi.mock('./platform', () => ({ isNative: isNativeMock }));

const httpMock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), getDataUrl: vi.fn() }));
vi.mock('./nativeHttp', () => ({ nativeHttp: httpMock }));

const discoverMock = vi.hoisted(() => vi.fn());
vi.mock('./discovery', () => ({ discover: discoverMock }));

const mdnsMock = vi.hoisted(() => ({ zeroconfMdns: { browse: () => () => {} } }));
vi.mock('./mdns', () => mdnsMock);

const launchMock = vi.hoisted(() => ({ runLaunch: vi.fn() }));
vi.mock('./launch', () => launchMock);

const wolMock = vi.hoisted(() => ({ sendWake: vi.fn() }));
vi.mock('./wol', () => wolMock);

import { describe as describeError } from './api';
import { tv } from './tv';

const plan: Plan = {
  service_id: 'tubi',
  service_name: 'Tubi',
  kind: 'deep_link',
  channel_id: '41468',
  content_id: 'abc',
  media_type: 'movie',
  post_launch_key: null,
  link_source: 'auto',
};

const session = (over: Partial<Session> = {}): Session => ({
  id: 1,
  film_id: 7,
  service_id: 'tubi',
  plan: 'deep_link',
  status: 'playing',
  started_at: '2026-12-19T00:00:00',
  last_position_s: null,
  duration_s: null,
  launch_check: 'pending',
  diary_entry_id: null,
  manual: false,
  title: 'Film',
  poster_url: null,
  backdrop_url: null,
  year: null,
  runtime: null,
  channel_id: null,
  ...over,
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'content-type': 'application/json' } });
}

function setTv(ip = '192.168.1.66', name = 'Salon') {
  upsertDevice({ mac: 'd8:31:34:aa:bb:cc', ip, name, model: null });
  saveSettings({ tvMac: 'd8:31:34:aa:bb:cc' });
}

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  isNativeMock.mockReturnValue(true);
  httpMock.get.mockRejectedValue(new Error('network'));
  httpMock.post.mockRejectedValue(new Error('network'));
  httpMock.getDataUrl.mockResolvedValue('data:image/png;base64,AAA');
  wolMock.sendWake.mockResolvedValue(undefined);
  discoverMock.mockResolvedValue([]);
  launchMock.runLaunch.mockResolvedValue({ ok: true, position_s: 1, duration_s: 2 });
});

afterEach(() => vi.unstubAllGlobals());

describe('tv façade (native)', () => {
  it('status is not_set when no TV is chosen', async () => {
    expect(await tv.status()).toBe('not_set');
    expect(httpMock.get).not.toHaveBeenCalled();
  });

  it('status is connected when device-info answers', async () => {
    setTv();
    httpMock.get.mockResolvedValue({ status: 200, text: '<device-info><user-device-name>Salon</user-device-name></device-info>' });
    expect(await tv.status()).toBe('connected');
    expect(httpMock.get.mock.calls[0][0]).toBe('http://192.168.1.66:8060/query/device-info');
  });

  it('status reports control_disabled on 403', async () => {
    setTv();
    httpMock.get.mockResolvedValue({ status: 403, text: '' });
    expect(await tv.status()).toBe('control_disabled');
  });

  it('press rejects keys outside the allow-list without touching the TV', async () => {
    setTv();
    await expect(tv.press('Bogus')).rejects.toBeInstanceOf(RokuError);
    expect(httpMock.post).not.toHaveBeenCalled();
    httpMock.post.mockResolvedValue({ status: 200, text: '' });
    await tv.press('Down');
    expect(httpMock.post.mock.calls[0][0]).toBe('http://192.168.1.66:8060/keypress/Down');
  });

  it('press re-discovers once when the cached IP stops answering', async () => {
    setTv('192.168.1.99', 'Salon');
    httpMock.post
      .mockRejectedValueOnce(new Error('timeout'))
      .mockResolvedValue({ status: 200, text: '' });
    discoverMock.mockResolvedValue([{ ip: '192.168.1.66', name: 'Salon', model: null, mac: 'd8:31:34:aa:bb:cc' }]);
    await tv.press('Home');
    expect(discoverMock).toHaveBeenCalledOnce();
    expect(discoverMock.mock.calls[0][0]).toMatchObject({ cachedIp: '192.168.1.99' });
    expect(httpMock.post.mock.calls.map((c) => c[0])).toEqual([
      'http://192.168.1.99:8060/keypress/Home',
      'http://192.168.1.66:8060/keypress/Home',
    ]);
    expect(loadSettings()).toMatchObject({ tvMac: 'd8:31:34:aa:bb:cc' });
  });

  it('press gives up after one re-discovery that finds no matching TV', async () => {
    setTv('192.168.1.99', 'Salon');
    await expect(tv.press('Home')).rejects.toBeInstanceOf(RokuUnreachable);
    expect(discoverMock).toHaveBeenCalledOnce();
    expect(httpMock.post).toHaveBeenCalledOnce();
  });

  it('apps puts subscribed channels first in configured order', async () => {
    setTv();
    httpMock.get.mockResolvedValue({
      status: 200,
      text: '<apps><app id="41468">Tubi</app><app id="13">Prime Video</app><app id="12">Netflix</app></apps>',
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json({ subscribed_channels: ['13'] })));
    expect(await tv.apps()).toEqual([
      { id: '13', name: 'Prime Video', subscribed: true },
      { id: '41468', name: 'Tubi', subscribed: false },
      { id: '12', name: 'Netflix', subscribed: false },
    ]);
  });

  it('iconUrl memoises the data URL', async () => {
    setTv();
    expect(await tv.iconUrl('13')).toBe('data:image/png;base64,AAA');
    expect(await tv.iconUrl('13')).toBe('data:image/png;base64,AAA');
    expect(httpMock.getDataUrl).toHaveBeenCalledOnce();
  });

  it('nowPlaying reads only the TV, never the session API', async () => {
    setTv();
    httpMock.get.mockImplementation(async (url: string) => {
      if (url.endsWith('/query/active-app')) return { status: 200, text: '<active-app><app id="41468">Tubi</app></active-app>' };
      if (url.endsWith('/query/media-player')) return { status: 200, text: '<player state="play"><position>5000 ms</position><duration>90000 ms</duration></player>' };
      throw new Error('unexpected ' + url);
    });
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    expect(await tv.nowPlaying()).toEqual({
      app: { id: '41468', name: 'Tubi' },
      state: 'play',
      position_s: 5,
      duration_s: 90,
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('play runs the returned action and reports the verification result', async () => {
    setTv();
    const action = { channel_id: '41468', params: { contentId: 'abc' }, post_launch: null };
    const resBody = { plan, session_id: 1, action };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
      if (url.endsWith('/api/films/7/play')) return json(resBody);
      if (url.endsWith('/api/sessions/1')) return json(session());
      if (url.endsWith('/api/sessions/1/launch-check')) return json(session({ launch_check: 'ok' }));
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    const onSession = vi.fn();
    await tv.play(7, plan, onSession);
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(launchMock.runLaunch.mock.calls[0][1]).toEqual(resBody);
    const checkCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/launch-check'))!;
    expect(JSON.parse((checkCall[1] as RequestInit).body as string)).toEqual({
      ok: true,
      position_s: 1,
      duration_s: 2,
      link_source: 'auto',
    });
    expect(onSession).toHaveBeenLastCalledWith(expect.objectContaining({ id: 1 }));
  });

  it('play still marks the session failed and propagates when the TV is unreachable', async () => {
    setTv();
    const action = { channel_id: '41468', params: null, post_launch: null };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
      if (url.endsWith('/api/films/7/play')) return json({ session_id: 1, plan, action });
      if (url.endsWith('/api/sessions/1')) return json(session());
      if (url.endsWith('/api/sessions/1/launch-check')) return json(session({ launch_check: 'failed' }));
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    launchMock.runLaunch.mockRejectedValue(new RokuUnreachable('timeout'));
    await expect(tv.play(7, plan, () => {})).rejects.toBeInstanceOf(RokuUnreachable);
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    const checkCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/launch-check'))!;
    expect(JSON.parse((checkCall[1] as RequestInit).body as string)).toMatchObject({ ok: false });
  });

  it('play returns without launching when the direct-mode backend already launched', async () => {
    setTv();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        if (url.endsWith('/api/films/7/play')) return json({ plan, session_id: 1, action: null });
        if (url.endsWith('/api/sessions/1')) return json(session({ launch_check: 'ok' }));
        throw new Error('unexpected ' + url);
      }),
    );
    await tv.play(7, plan, () => {});
    expect(launchMock.runLaunch).not.toHaveBeenCalled();
  });

  it('toutvLaunch runs the returned action and reports no session', async () => {
    setTv();
    const action = { channel_id: '634176', params: { contentId: 'slug', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: null, action };
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(json(resBody)));
    launchMock.runLaunch.mockResolvedValue(null);
    await tv.toutvLaunch('film', 'slug');
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(launchMock.runLaunch.mock.calls[0][1]).toEqual(resBody);
  });

  it('toutvLaunch reports the launch check when the response has a session', async () => {
    setTv();
    const action = { channel_id: '634176', params: { contentId: 'slug', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: 2, action };
    const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
      if (url.endsWith('/api/toutv/titles/film/slug/launch')) return json(resBody);
      if (url.endsWith('/api/sessions/2')) return json(session({ id: 2 }));
      if (url.endsWith('/api/sessions/2/launch-check')) return json(session({ id: 2, launch_check: 'ok' }));
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    launchMock.runLaunch.mockResolvedValue({ ok: true, position_s: 3, duration_s: 4 });
    await tv.toutvLaunch('film', 'slug');
    const checkCall = fetchMock.mock.calls.find((c) => String(c[0]).endsWith('/launch-check'))!;
    expect(JSON.parse((checkCall[1] as RequestInit).body as string)).toEqual({
      ok: true, position_s: 3, duration_s: 4, link_source: 'auto',
    });
  });

  it('youtubeLaunch runs the action and does not post a launch check', async () => {
    setTv();
    const action = { channel_id: '837', params: { contentId: 'vid', mediaType: 'movie' }, post_launch: null };
    const resBody = { plan, session_id: null, action };
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('/api/youtube/videos/vid/launch')) return json(resBody);
      throw new Error('unexpected ' + url);
    });
    vi.stubGlobal('fetch', fetchMock);
    launchMock.runLaunch.mockResolvedValue(null);
    await tv.youtubeLaunch('vid');
    expect(launchMock.runLaunch).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls.some((c) => String(c[0]).endsWith('/launch-check'))).toBe(false);
  });

  it('choose upserts the device and stores its MAC in settings', () => {
    tv.choose({ ip: '192.168.1.66', name: 'Sharp Roku TV', model: 'Sharp Roku TV', mac: 'd8:31:34:aa:bb:cc' });
    expect(loadSettings()).toMatchObject({ tvMac: 'd8:31:34:aa:bb:cc' });
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: '192.168.1.66', name: 'Sharp Roku TV' });
  });

  it('select stores the MAC in settings', () => {
    tv.select('aa:bb:cc:dd:ee:ff');
    expect(loadSettings().tvMac).toBe('aa:bb:cc:dd:ee:ff');
  });

  it('forget clears tvMac and removes the device when forgetting the current TV', () => {
    setTv();
    tv.forget('d8:31:34:aa:bb:cc');
    expect(loadSettings().tvMac).toBeNull();
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toBeUndefined();
  });

  it('forget leaves tvMac alone when forgetting another device', () => {
    setTv();
    tv.forget('aa:bb:cc:dd:ee:ff');
    expect(loadSettings().tvMac).toBe('d8:31:34:aa:bb:cc');
  });

  it('press re-discovers when the remembered device lost its IP to a recycled lease', async () => {
    upsertDevice({ mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: 'Salon', model: null });
    saveSettings({ tvMac: 'd8:31:34:aa:bb:cc' });
    upsertDevice({ mac: 'aa:bb:cc:dd:ee:ff', ip: '192.168.1.66', name: 'Chambre', model: null });
    expect(deviceByMac('d8:31:34:aa:bb:cc')?.ip).toBeNull();
    discoverMock.mockResolvedValue([{ ip: '192.168.1.70', name: 'Salon', model: null, mac: 'd8:31:34:aa:bb:cc' }]);
    httpMock.post.mockResolvedValue({ status: 200, text: '' });
    await tv.press('Home');
    expect(httpMock.post.mock.calls.map((c) => c[0])).toEqual(['http://192.168.1.70:8060/keypress/Home']);
    expect(deviceByMac('d8:31:34:aa:bb:cc')?.ip).toBe('192.168.1.70');
  });

  const DEVICE_INFO =
    '<device-info><network-type>wifi</network-type><wifi-mac>d8:31:34:aa:bb:cc</wifi-mac><user-device-name>Salon</user-device-name></device-info>';

  it('status is unreachable when a remembered TV stops answering', async () => {
    setTv();
    httpMock.get.mockResolvedValueOnce({ status: 200, text: DEVICE_INFO });
    expect(await tv.status()).toBe('connected');
    httpMock.get.mockRejectedValue(new Error('timeout'));
    expect(await tv.status()).toBe('unreachable');
  });

  it('status is standby when the TV answers with its screen off', async () => {
    setTv();
    for (const mode of ['DisplayOff', 'Ready']) {
      httpMock.get.mockResolvedValueOnce({ status: 200, text: `<device-info><power-mode>${mode}</power-mode></device-info>` });
      expect(await tv.status()).toBe('standby');
    }
    httpMock.get.mockResolvedValueOnce({ status: 200, text: '<device-info><power-mode>PowerOn</power-mode></device-info>' });
    expect(await tv.status()).toBe('connected');
  });

  it('wake turns a screen-off TV on without WoL', async () => {
    setTv();
    httpMock.get.mockResolvedValue({ status: 200, text: '<device-info><power-mode>DisplayOff</power-mode></device-info>' });
    httpMock.post.mockResolvedValue({ status: 200, text: '' });
    await tv.wake();
    expect(wolMock.sendWake).not.toHaveBeenCalled();
    expect(httpMock.post).toHaveBeenCalledWith('http://192.168.1.66:8060/keypress/PowerOn', expect.any(Number));
  });

  it('wake sends WoL, waits for device-info, then PowerOn', async () => {
    vi.useFakeTimers();
    try {
      setTv();
      httpMock.get.mockResolvedValueOnce({ status: 200, text: DEVICE_INFO });
      await tv.status();
      httpMock.get.mockReset();
      httpMock.get
        .mockRejectedValueOnce(new Error('timeout'))
        .mockRejectedValueOnce(new Error('timeout'))
        .mockResolvedValue({ status: 200, text: DEVICE_INFO });
      httpMock.post.mockResolvedValue({ status: 200, text: '' });
      const woke = tv.wake();
      await vi.advanceTimersByTimeAsync(5000);
      await woke;
      expect(wolMock.sendWake).toHaveBeenCalledWith('d8:31:34:aa:bb:cc', '192.168.1.66');
      expect(httpMock.post).toHaveBeenCalledWith('http://192.168.1.66:8060/keypress/PowerOn', expect.any(Number));
    } finally {
      vi.useRealTimers();
    }
  });

  it('wake gives up after 15 s without sending PowerOn', async () => {
    vi.useFakeTimers();
    try {
      setTv();
      httpMock.get.mockResolvedValueOnce({ status: 200, text: DEVICE_INFO });
      await tv.status();
      httpMock.get.mockRejectedValue(new Error('timeout'));
      const woke = expect(tv.wake()).rejects.toBeInstanceOf(RokuUnreachable);
      await vi.advanceTimersByTimeAsync(20_000);
      await woke;
      expect(httpMock.post).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it('wake refuses when no TV is selected', async () => {
    await expect(tv.wake()).rejects.toBeInstanceOf(RokuUnreachable);
    expect(wolMock.sendWake).not.toHaveBeenCalled();
  });

  it('canWake is false with no TV selected and true with a cached MAC', () => {
    expect(tv.canWake()).toBe(false);
    setTv();
    expect(tv.canWake()).toBe(true);
  });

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
});

describe('tv façade (browser)', () => {
  beforeEach(() => {
    isNativeMock.mockReturnValue(false);
  });

  it('delegates calls to the backend endpoints', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => json({ ok: true }));
    vi.stubGlobal('fetch', fetchMock);
    await tv.press('Home');
    await tv.launchApp('13');
    expect(fetchMock.mock.calls.map((c) => [c[1]?.method, c[0]])).toEqual([
      ['POST', '/api/remote/key/Home'],
      ['POST', '/api/remote/apps/13/launch'],
    ]);
    expect(await tv.iconUrl('13')).toBe('/api/remote/apps/13/icon');
    expect(await tv.find()).toEqual([]);
  });

  it('status maps backend health', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({ tv: 'connected' })));
    expect(await tv.status()).toBe('connected');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValueOnce(json({ tv: 'remote' })));
    expect(await tv.status()).toBe('unreachable');
  });

  it('wake asks the server to turn the TV on', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => json({ waking: true }));
    vi.stubGlobal('fetch', fetchMock);
    await tv.wake();
    expect(fetchMock.mock.calls.map((c) => [c[1]?.method, c[0]])).toEqual([['POST', '/api/tv/wake']]);
  });

  it('play polls the session until launch_check leaves pending', async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json({ session_id: 1, plan }))
      .mockResolvedValueOnce(json(session({ launch_check: 'pending' })))
      .mockResolvedValueOnce(json(session({ launch_check: 'ok' })));
    vi.stubGlobal('fetch', fetchMock);
    const onSession = vi.fn();
    const p = tv.play(7, plan, onSession);
    await vi.advanceTimersByTimeAsync(2000);
    await p;
    expect(onSession).toHaveBeenCalledTimes(2);
    expect(onSession).toHaveBeenLastCalledWith(expect.objectContaining({ launch_check: 'ok' }));
    vi.useRealTimers();
  });
});

describe('describe() for Roku errors', () => {
  it('maps unreachable and control-disabled errors to user messages', () => {
    expect(describeError(new RokuUnreachable('x'))).toContain('TV not reachable');
    expect(describeError(new Error('other'))).toBe('Error: other');
  });
});
