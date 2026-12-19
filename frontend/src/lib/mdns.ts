import { ZeroConf } from '@mhaberler/capacitor-zeroconf-nsd';
import type { Mdns } from './discovery';

const REQUEST = { type: '_airplay._tcp.', domain: 'local.' };

export const zeroconfMdns: Mdns = {
  browse(onService) {
    ZeroConf.watch(REQUEST, (r) => {
      if (r?.action === 'resolved' && r.service) {
        onService({ addresses: r.service.ipv4Addresses ?? [], txt: r.service.txtRecord ?? {} });
      }
    }).catch(() => {});
    return () => { ZeroConf.unwatch(REQUEST).catch(() => {}); };
  },
};
