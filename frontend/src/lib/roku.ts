export const ECP_PORT = 8060;
const TIMEOUT_MS = 2000;
const LAUNCH_TIMEOUT_MS = 10_000; // cold-start launch of Prime took >2 s (Checkpoint 7a)

export type HttpResponse = { status: number; text: string };
export type Http = {
  get(url: string, timeoutMs: number): Promise<HttpResponse>;
  post(url: string, timeoutMs: number): Promise<HttpResponse>;
  getDataUrl(url: string, timeoutMs: number): Promise<string>;
};
export class RokuError extends Error {}
export class RokuUnreachable extends RokuError {}
export class RokuControlDisabled extends RokuError {}
export type RokuApp = { id: string; name: string };
export type MediaState = { state: string; position_s: number | null; duration_s: number | null };

const msToS = (t: string | null | undefined) => (t ? Math.floor(parseInt(t, 10) / 1000) : null);

export class RokuClient {
  private base: string;
  constructor(public readonly ip: string, private http: Http) {
    this.base = `http://${ip}:${ECP_PORT}`;
  }

  private async send(method: 'GET' | 'POST', path: string, timeoutMs = TIMEOUT_MS): Promise<string> {
    let res: HttpResponse;
    try {
      res = await (method === 'GET' ? this.http.get : this.http.post).call(this.http, this.base + path, timeoutMs);
    } catch (e) {
      throw new RokuUnreachable(`${method} ${path}: ${e}`);
    }
    if (res.status === 403) throw new RokuControlDisabled('TV refused control: enable Settings > System > Advanced system settings > Control by mobile apps');
    if (res.status >= 400) throw new RokuError(`${method} ${path} -> HTTP ${res.status}`);
    return res.text;
  }

  private async xml(path: string): Promise<Element> {
    const doc = new DOMParser().parseFromString(await this.send('GET', path), 'application/xml');
    if (doc.querySelector('parsererror')) throw new RokuError(`GET ${path}: invalid XML`);
    return doc.documentElement;
  }

  keypress(key: string) { return this.send('POST', `/keypress/${encodeURIComponent(key)}`).then(() => {}); }

  launch(channelId: string, params?: Record<string, string> | null) {
    const q = params ? `?${new URLSearchParams(params)}` : '';
    return this.send('POST', `/launch/${channelId}${q}`, LAUNCH_TIMEOUT_MS).then(() => {});
  }

  async apps(): Promise<RokuApp[]> {
    return [...(await this.xml('/query/apps')).getElementsByTagName('app')].map((a) => ({
      id: a.getAttribute('id') ?? '', name: (a.textContent ?? '').trim(),
    }));
  }

  async activeApp(): Promise<RokuApp | null> {
    const app = (await this.xml('/query/active-app')).getElementsByTagName('app')[0];
    const id = app?.getAttribute('id');
    if (!id || app?.getAttribute('type') === 'home') return null;
    return { id, name: (app.textContent ?? '').trim() };
  }

  async mediaPlayer(): Promise<MediaState> {
    const root = await this.xml('/query/media-player');
    const text = (tag: string) => root.getElementsByTagName(tag)[0]?.textContent;
    return { state: root.getAttribute('state') ?? 'none', position_s: msToS(text('position')), duration_s: msToS(text('duration')) };
  }

  async deviceInfo(): Promise<Record<string, string>> {
    return Object.fromEntries([...(await this.xml('/query/device-info')).children].map((c) => [c.tagName, c.textContent ?? '']));
  }

  iconDataUrl(appId: string): Promise<string> {
    return this.http.getDataUrl(`${this.base}/query/icon/${encodeURIComponent(appId)}`, TIMEOUT_MS);
  }
}

const REMOTE_KEYS = new Set([
  'Up', 'Down', 'Left', 'Right', 'Select', 'Back', 'Home', 'Info',
  'Rev', 'Play', 'Fwd', 'InstantReplay',
  'VolumeUp', 'VolumeDown', 'VolumeMute', 'Power',
  'Backspace', 'Enter',
]);

export function isRemoteKey(key: string): boolean {
  return REMOTE_KEYS.has(key) || (key.startsWith('Lit_') && key.length === 5);
}
