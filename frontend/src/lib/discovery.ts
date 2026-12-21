import { ECP_PORT, type Http } from './roku';
import { macFrom } from './devices';

export type MdnsService = { addresses: string[]; txt: Record<string, string> };
export type Mdns = { browse(onService: (s: MdnsService) => void): () => void };
export type FoundTv = { ip: string; name: string; model: string | null; mac: string | null };

const IPV4 = /^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$/;
const DEFAULT_SUBNETS = ['192.168.1', '192.168.0', '10.0.0'];
const PROBE_TIMEOUT_MS = 700;

export function rokuCandidates(s: MdnsService): string[] {
  return s.txt.integrator === 'Roku' ? s.addresses.filter((a) => IPV4.test(a)) : [];
}

export function scanSubnets(known: string[]): string[] {
  const prefixes = known.filter((ip) => IPV4.test(ip)).map((ip) => ip.split('.').slice(0, 3).join('.'));
  return [...new Set([...prefixes, ...DEFAULT_SUBNETS])];
}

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

async function pool<T>(items: T[], size: number, fn: (t: T) => Promise<void>) {
  let i = 0;
  await Promise.all(Array.from({ length: Math.min(size, items.length) }, async () => {
    while (i < items.length) await fn(items[i++]);
  }));
}

export async function discover(o: { http: Http; mdns: Mdns; cachedIp: string | null; mdnsWaitMs?: number; concurrency?: number }): Promise<FoundTv[]> {
  const seen: string[] = [];
  const stop = o.mdns.browse((s) => seen.push(...rokuCandidates(s)));
  await new Promise((r) => setTimeout(r, o.mdnsWaitMs ?? 3000));
  stop();
  const found = new Map<string, FoundTv>();
  for (const tv of await Promise.all([...new Set(seen)].map((ip) => confirm(ip, o.http)))) if (tv) found.set(tv.ip, tv);
  if (found.size) return [...found.values()];
  for (const subnet of scanSubnets([o.cachedIp ?? '', ...seen])) {
    const ips = Array.from({ length: 254 }, (_, n) => `${subnet}.${n + 1}`);
    await pool(ips, o.concurrency ?? 64, async (ip) => { const tv = await confirm(ip, o.http); if (tv) found.set(ip, tv); });
    if (found.size) break;
  }
  return [...found.values()];
}
