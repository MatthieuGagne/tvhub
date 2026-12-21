import { beforeEach, describe, expect, it } from 'vitest';
import { loadSettings, resolveToken, saveSettings } from './settings';

describe('settings token saving', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  it('keeps the existing token when the input is empty', () => {
    saveSettings({ baseUrl: 'https://tvhub.example', token: 'saved-token' });
    const saved = saveSettings({
      baseUrl: 'https://tvhub.example',
      token: resolveToken('', loadSettings().token),
    });
    expect(saved.token).toBe('saved-token');
  });

  it('replaces the existing token when the input is non-empty', () => {
    saveSettings({ baseUrl: 'https://tvhub.example', token: 'saved-token' });
    const saved = saveSettings({
      baseUrl: 'https://tvhub.example',
      token: resolveToken('new-token', loadSettings().token),
    });
    expect(saved.token).toBe('new-token');
  });

  it('uses the entered token when none is saved', () => {
    const saved = saveSettings({ baseUrl: 'https://tvhub.example', token: resolveToken('first-token', '') });
    expect(saved.token).toBe('first-token');
  });

  it('migrates a legacy tvIp to tvMac via the device store', () => {
    localStorage.setItem('tvhub.devices', JSON.stringify([
      { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: 'Salon', lastSeen: 1 },
    ]));
    localStorage.setItem('tvhub.settings', JSON.stringify({ baseUrl: 'https://x', token: 't', tvIp: '192.168.1.66', tvName: 'Salon' }));
    expect(loadSettings()).toEqual({ baseUrl: 'https://x', token: 't', tvMac: 'd8:31:34:aa:bb:cc' });
  });

  it('persists the migrated tvMac and drops the legacy tvIp', () => {
    localStorage.setItem('tvhub.devices', JSON.stringify([
      { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: 'Salon', lastSeen: 1 },
    ]));
    localStorage.setItem('tvhub.settings', JSON.stringify({ baseUrl: 'https://x', token: 't', tvIp: '192.168.1.66', tvName: 'Salon' }));
    expect(loadSettings().tvMac).toBe('d8:31:34:aa:bb:cc');
    expect(localStorage.getItem('tvhub.settings')).not.toContain('"tvIp"');
  });

  it('leaves tvMac null when a legacy tvIp has no device record', () => {
    localStorage.setItem('tvhub.settings', JSON.stringify({ baseUrl: '', token: '', tvIp: '192.168.1.99', tvName: 'Salon' }));
    expect(loadSettings().tvMac).toBeNull();
  });
});
