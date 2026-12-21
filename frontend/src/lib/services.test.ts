import { describe, expect, it } from 'vitest';
import { matchInstalledApps, ruleForApp, servicesSaveBody } from './services';
import type { ServiceInfo } from './api';

const services: ServiceInfo[] = [
  { id: 'tubi', name: 'Tubi', channel_id: '41468', app_name_re: '^Tubi', deep_linkable: true, subscribed: false, priority: 1000 },
  { id: 'crave', name: 'Crave', channel_id: null, app_name_re: '^Crave', deep_linkable: false, subscribed: false, priority: 1000 },
  { id: 'plex', name: 'Plex', channel_id: '13535', app_name_re: '^Plex - Free', deep_linkable: true, subscribed: false, priority: 1000 },
];

describe('services matching', () => {
  it('matches an installed app to its rule', () => {
    expect(ruleForApp('Crave', services)?.id).toBe('crave');
    expect(ruleForApp('Netflix', services)).toBeUndefined();
  });

  it('maps installed apps to channel ids', () => {
    const apps = [
      { id: '12', name: 'Crave' },
      { id: '41468', name: 'Tubi' },
      { id: '13535', name: 'Plex - Free' },
    ];
    const matched = matchInstalledApps(apps, services);
    expect(matched.get('crave')).toBe('12');
    expect(matched.get('tubi')).toBe('41468');
    expect(matched.get('plex')).toBe('13535');
  });

  it('builds the save body with reported channel ids', () => {
    const apps = [{ id: '12', name: 'Crave' }, { id: '41468', name: 'Tubi' }];
    expect(servicesSaveBody(['crave', 'tubi'], services, apps)).toEqual({
      services: [{ id: 'crave', channel_id: '12' }, { id: 'tubi', channel_id: '41468' }],
    });
  });
});
