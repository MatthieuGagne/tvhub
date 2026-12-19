import { CapacitorHttp } from '@capacitor/core';
import type { Http } from './roku';

const opts = (url: string, ms: number) => ({ url, connectTimeout: ms, readTimeout: ms, responseType: 'text' as const });

export const nativeHttp: Http = {
  async get(url, ms) {
    const r = await CapacitorHttp.get(opts(url, ms));
    return { status: r.status, text: String(r.data ?? '') };
  },
  async post(url, ms) {
    const r = await CapacitorHttp.post({ ...opts(url, ms), data: '' });
    return { status: r.status, text: String(r.data ?? '') };
  },
  async getDataUrl(url, ms) {
    const r = await CapacitorHttp.get({ url, connectTimeout: ms, readTimeout: ms, responseType: 'blob' });
    if (r.status >= 400) throw new Error(`HTTP ${r.status}`);
    return `data:${r.headers['Content-Type'] ?? r.headers['content-type'] ?? 'image/png'};base64,${r.data}`;
  },
};
