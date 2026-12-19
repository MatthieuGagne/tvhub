import { describe, expect, it } from 'vitest';
import { RokuClient, RokuControlDisabled, RokuError, RokuUnreachable, type Http } from './roku';

function fakeHttp(routes: Record<string, string | number>, log: string[] = []): Http {
  const answer = async (method: string, url: string) => {
    log.push(`${method} ${url}`);
    const path = new URL(url).pathname + new URL(url).search;
    const r = routes[path] ?? routes[new URL(url).pathname];
    if (r === undefined) throw new Error('network');
    return typeof r === 'number' ? { status: r, text: '' } : { status: 200, text: r };
  };
  return {
    get: (u) => answer('GET', u),
    post: (u) => answer('POST', u),
    getDataUrl: async (u) => `data:image/png;base64,${btoa(u)}`,
  };
}

describe('RokuClient', () => {
  it('parses apps', async () => {
    const roku = new RokuClient('1.2.3.4', fakeHttp({
      '/query/apps': '<apps><app id="41468" type="appl">Tubi - Free Movies &amp; TV</app><app id="13">Prime Video</app></apps>',
    }));
    expect(await roku.apps()).toEqual([{ id: '41468', name: 'Tubi - Free Movies & TV' }, { id: '13', name: 'Prime Video' }]);
  });

  it('home screen active app is null', async () => {
    const roku = new RokuClient('h', fakeHttp({ '/query/active-app': '<active-app><app>Roku</app></active-app>' }));
    expect(await roku.activeApp()).toBeNull();
  });

  it('home screen active app with id and type home is null', async () => {
    const roku = new RokuClient('h', fakeHttp({
      '/query/active-app': '<active-app>\n\t<app id="562859" type="home" version="26.40.12" ui-location="home">Roku Dynamic Menu</app>\n</active-app>',
    }));
    expect(await roku.activeApp()).toBeNull();
  });

  it('active app after launch', async () => {
    const roku = new RokuClient('h', fakeHttp({
      '/query/active-app': '<active-app><app id="13" type="appl">Prime Video</app></active-app>',
    }));
    expect(await roku.activeApp()).toEqual({ id: '13', name: 'Prime Video' });
  });

  it('parses media player ms to s', async () => {
    const roku = new RokuClient('h', fakeHttp({
      '/query/media-player': '<player error="false" state="play"><position>61500 ms</position><duration>5400000 ms</duration></player>',
    }));
    expect(await roku.mediaPlayer()).toEqual({ state: 'play', position_s: 61, duration_s: 5400 });
  });

  it('media player without position or duration', async () => {
    const roku = new RokuClient('h', fakeHttp({
      '/query/media-player': '<player error="false" state="close"></player>',
    }));
    expect(await roku.mediaPlayer()).toEqual({ state: 'close', position_s: null, duration_s: null });
  });

  it('launch encodes params and uses port 8060', async () => {
    const log: string[] = [];
    const roku = new RokuClient('1.2.3.4', fakeHttp({ '/launch/41468': '' }, log));
    await roku.launch('41468', { contentId: 'a b', mediaType: 'movie' });
    expect(log).toEqual(['POST http://1.2.3.4:8060/launch/41468?contentId=a+b&mediaType=movie']);
  });

  it('launch without params has no query string', async () => {
    const log: string[] = [];
    await new RokuClient('1.2.3.4', fakeHttp({ '/launch/13': '' }, log)).launch('13');
    expect(log).toEqual(['POST http://1.2.3.4:8060/launch/13']);
  });

  it('keypress encodes Lit_ keys', async () => {
    const log: string[] = [];
    await new RokuClient('h', fakeHttp({ '/keypress/Lit_%23': '' }, log)).keypress('Lit_#');
    expect(log[0]).toBe('POST http://h:8060/keypress/Lit_%23');
  });

  it('403 is control disabled, network error is unreachable', async () => {
    await expect(new RokuClient('h', fakeHttp({ '/keypress/Home': 403 })).keypress('Home')).rejects.toBeInstanceOf(RokuControlDisabled);
    await expect(new RokuClient('h', fakeHttp({})).keypress('Home')).rejects.toBeInstanceOf(RokuUnreachable);
  });

  it('500 is a plain RokuError', async () => {
    await expect(new RokuClient('h', fakeHttp({ '/query/device-info': 500 })).deviceInfo()).rejects.toBeInstanceOf(RokuError);
  });

  it('invalid XML is a plain RokuError', async () => {
    await expect(new RokuClient('h', fakeHttp({ '/query/apps': '<apps>' })).apps()).rejects.toBeInstanceOf(RokuError);
  });

  it('device info to record', async () => {
    const roku = new RokuClient('h', fakeHttp({ '/query/device-info': '<device-info><user-device-name>Salon</user-device-name><model-name>Sharp Roku TV</model-name></device-info>' }));
    expect(await roku.deviceInfo()).toMatchObject({ 'user-device-name': 'Salon', 'model-name': 'Sharp Roku TV' });
  });

  it('icon returns a data url from port 8060', async () => {
    const roku = new RokuClient('1.2.3.4', fakeHttp({}));
    expect(await roku.iconDataUrl('13')).toBe(`data:image/png;base64,${btoa('http://1.2.3.4:8060/query/icon/13')}`);
  });
});
