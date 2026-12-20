import { beforeEach, describe, expect, it } from 'vitest';
import { deviceAt, loadDevices, macFrom, rememberDevice } from './devices';

const info = (over: Record<string, string> = {}) => ({
  'network-type': 'wifi', 'wifi-mac': 'D8:31:34:AA:BB:CC', 'user-device-name': 'Salon', ...over,
});

beforeEach(() => localStorage.clear());

describe('devices', () => {
  it('reads the MAC of the active network, normalized', () => {
    expect(macFrom(info())).toBe('d8:31:34:aa:bb:cc');
    expect(macFrom({ 'network-type': 'ethernet', 'ethernet-mac': '00-11-22-33-44-55', 'wifi-mac': 'd8:31:34:aa:bb:cc' })).toBe('00:11:22:33:44:55');
    expect(macFrom({ 'wifi-mac': 'd8:31:34:aa:bb:cc' })).toBe('d8:31:34:aa:bb:cc');
    expect(macFrom({ 'wifi-mac': 'garbage' })).toBeNull();
    expect(macFrom({})).toBeNull();
  });

  it('keeps one record per MAC and follows IP changes', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.70', info());
    expect(loadDevices()).toHaveLength(1);
    expect(deviceAt('192.168.1.70')).toMatchObject({ mac: 'd8:31:34:aa:bb:cc', name: 'Salon' });
    expect(deviceAt('192.168.1.66')).toBeUndefined();
  });

  it('ignores device-info without a MAC', () => {
    rememberDevice('192.168.1.66', { 'user-device-name': 'Salon' });
    expect(loadDevices()).toEqual([]);
  });

  it('survives a corrupt store', () => {
    localStorage.setItem('tvhub.devices', '{not json');
    expect(loadDevices()).toEqual([]);
  });

  it('skips non-device elements in the store', () => {
    localStorage.setItem(
      'tvhub.devices',
      JSON.stringify([null, 1, { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: null, lastSeen: 1 }]),
    );
    const devices = loadDevices();
    expect(devices).toHaveLength(1);
    expect(deviceAt('192.168.1.66')).toBeDefined();
  });
});
