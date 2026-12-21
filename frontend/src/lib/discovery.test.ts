import { describe, expect, it } from 'vitest';
import { confirm, discover, rokuCandidates, scanSubnets, type Mdns } from './discovery';
import type { Http } from './roku';

const INFO = (name: string) => `<device-info><user-device-name>${name}</user-device-name></device-info>`;

function http(tvs: Record<string, string>): Http & { hits: string[] } {
  const hits: string[] = [];
  const get = async (url: string) => {
    hits.push(url);
    const ip = new URL(url).hostname;
    if (!(ip in tvs)) throw new Error('timeout');
    return { status: 200, text: INFO(tvs[ip]) };
  };
  return { hits, get, post: get, getDataUrl: async () => '' };
}

const mdnsOf = (...svcs: { addresses: string[]; txt: Record<string, string> }[]): Mdns => ({
  browse(cb) { svcs.forEach(cb); return () => {}; },
});

describe('discovery', () => {
  it('keeps only Roku-integrated AirPlay services, IPv4', () => {
    expect(rokuCandidates({ addresses: ['192.168.1.66', 'fe80::1'], txt: { integrator: 'Roku' } })).toEqual(['192.168.1.66']);
    expect(rokuCandidates({ addresses: ['192.168.1.9'], txt: { manufacturer: 'Apple' } })).toEqual([]);
  });

  it('orders subnets: known first, then defaults, unique', () => {
    expect(scanSubnets(['192.168.1.66', '10.0.0.5'])).toEqual(['192.168.1', '10.0.0', '192.168.0']);
  });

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

  it('confirm rejects non-Roku device-info', async () => {
    const h: Http = {
      get: async () => ({ status: 404, text: 'not found' }),
      post: async () => ({ status: 404, text: '' }),
      getDataUrl: async () => '',
    };
    expect(await confirm('10.0.0.2', h)).toBeNull();
  });

  it('mDNS hit confirmed by device-info', async () => {
    const h = http({ '192.168.1.66': 'Salon' });
    const found = await discover({ http: h, mdns: mdnsOf({ addresses: ['192.168.1.66'], txt: { integrator: 'Roku' } }), cachedIp: null, mdnsWaitMs: 10 });
    expect(found).toEqual([{ ip: '192.168.1.66', name: 'Salon', model: null, mac: null }]);
  });

  it('mDNS service that is not a Roku on 8060 is dropped, then scan finds it', async () => {
    const h = http({ '192.168.1.70': 'Chambre' });
    const found = await discover({ http: h, mdns: mdnsOf({ addresses: ['192.168.1.66'], txt: { integrator: 'Roku' } }), cachedIp: null, mdnsWaitMs: 10, concurrency: 64 });
    expect(found).toEqual([{ ip: '192.168.1.70', name: 'Chambre', model: null, mac: null }]);
    expect(h.hits.every((u) => u.includes(':8060/query/device-info'))).toBe(true);
  });

  it('scan starts with cached subnet and returns several TVs', async () => {
    const h = http({ '10.0.0.4': 'A', '10.0.0.200': 'B' });
    const found = await discover({ http: h, mdns: mdnsOf(), cachedIp: '10.0.0.9', mdnsWaitMs: 10, concurrency: 64 });
    expect(found.map((t) => t.name).sort()).toEqual(['A', 'B']);
    expect(new URL(h.hits[0]).hostname.startsWith('10.0.0.')).toBe(true);
  });
});
