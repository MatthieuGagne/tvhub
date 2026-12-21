import { beforeEach, describe, expect, it } from 'vitest';
import {
  deviceByMac, forgetDevice, groupByLocation, loadDevices, macFrom, mergeRemoteDevices,
  rememberDevice, updateDevice,
} from './devices';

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

  it('upserts one record per MAC and follows IP changes', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.70', info());
    expect(loadDevices()).toHaveLength(1);
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: '192.168.1.70', name: 'Salon' });
  });

  it('marks a recycled IP stale instead of deleting the older device', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.66', info({ 'wifi-mac': 'aa:bb:cc:dd:ee:ff', 'user-device-name': 'Chambre' }));
    expect(loadDevices()).toHaveLength(2);
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ ip: null, name: 'Salon' });
    expect(deviceByMac('aa:bb:cc:dd:ee:ff')).toMatchObject({ ip: '192.168.1.66', name: 'Chambre' });
  });

  it('keeps a user-set name across re-discovery', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon principal' });
    rememberDevice('192.168.1.66', info({ 'user-device-name': 'New name' }));
    expect(deviceByMac('d8:31:34:aa:bb:cc')?.name).toBe('Salon principal');
  });

  it('ignores device-info without a MAC', () => {
    rememberDevice('192.168.1.66', { 'user-device-name': 'Salon' });
    expect(loadDevices()).toEqual([]);
  });

  it('survives a corrupt store', () => {
    localStorage.setItem('tvhub.devices', '{not json');
    expect(loadDevices()).toEqual([]);
  });

  it('maps legacy records and skips non-device elements', () => {
    localStorage.setItem('tvhub.devices', JSON.stringify([
      null, 1, { mac: 'd8:31:34:aa:bb:cc', ip: '192.168.1.66', name: null, lastSeen: 1 },
    ]));
    const devices = loadDevices();
    expect(devices).toHaveLength(1);
    expect(devices[0]).toMatchObject({
      mac: 'd8:31:34:aa:bb:cc', name: '', model: null, location: '', ip: '192.168.1.66', lastSeen: 1,
    });
  });

  it('updates name and location', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home' });
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Salon', location: 'Home' });
  });

  it('forgets a device', () => {
    rememberDevice('192.168.1.66', info());
    forgetDevice('d8:31:34:aa:bb:cc');
    expect(loadDevices()).toEqual([]);
  });

  it('merges backend devices, backend winning durable fields', () => {
    rememberDevice('192.168.1.66', info());
    mergeRemoteDevices([
      { mac: 'd8:31:34:aa:bb:cc', name: 'Renamed', location: 'Home', model: 'Sharp' },
      { mac: 'aa:bb:cc:dd:ee:ff', name: 'Other', location: "Mom's Home", model: 'TCL' },
    ]);
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Renamed', location: 'Home', model: 'Sharp', ip: '192.168.1.66' });
    expect(deviceByMac('aa:bb:cc:dd:ee:ff')).toMatchObject({ name: 'Other', location: "Mom's Home", ip: null });
  });

  it('groups by location, unlabelled under Unknown', () => {
    rememberDevice('192.168.1.66', info());
    rememberDevice('192.168.1.67', info({ 'wifi-mac': 'aa:bb:cc:dd:ee:ff', 'user-device-name': 'Chambre' }));
    updateDevice('d8:31:34:aa:bb:cc', { location: 'Home' });
    updateDevice('aa:bb:cc:dd:ee:ff', { location: "Mom's Home" });
    const groups = groupByLocation(loadDevices());
    expect(groups.map((g) => g.location).sort()).toEqual(['Home', "Mom's Home"]);
    expect(groups.find((g) => g.location === 'Home')?.devices.map((d) => d.name)).toEqual(['Salon']);
  });
});
