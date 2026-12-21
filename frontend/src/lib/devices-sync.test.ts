import { beforeEach, describe, expect, it, vi } from 'vitest';
import { deviceByMac, rememberDevice, updateDevice } from './devices';
import { pushDevice, pushForget, syncDevices } from './devices-sync';

vi.mock('./api', () => ({
  api: { devices: vi.fn(), upsertDevice: vi.fn(), deleteDevice: vi.fn() },
}));

import { api } from './api';

const info = () => ({ 'network-type': 'wifi', 'wifi-mac': 'D8:31:34:AA:BB:CC', 'user-device-name': 'Salon' });

beforeEach(() => {
  localStorage.clear();
  vi.clearAllMocks();
  vi.mocked(api.devices).mockResolvedValue([]);
  vi.mocked(api.upsertDevice).mockResolvedValue({ mac: '', name: null, location: null, model: null, updated_at: '' });
  vi.mocked(api.deleteDevice).mockResolvedValue({ deleted: '' });
});

describe('devices-sync', () => {
  it('merges backend devices, keeping local ip/lastSeen', async () => {
    rememberDevice('192.168.1.66', info());
    vi.mocked(api.devices).mockResolvedValue([
      { mac: 'd8:31:34:aa:bb:cc', name: 'Renamed', location: 'Home', model: 'Sharp', updated_at: 'x' },
    ]);
    await syncDevices();
    expect(deviceByMac('d8:31:34:aa:bb:cc')).toMatchObject({ name: 'Renamed', location: 'Home', ip: '192.168.1.66' });
  });

  it('pushes durable fields on mutation', () => {
    rememberDevice('192.168.1.66', info());
    updateDevice('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home' });
    pushDevice('d8:31:34:aa:bb:cc');
    expect(api.upsertDevice).toHaveBeenCalledWith('d8:31:34:aa:bb:cc', { name: 'Salon', location: 'Home', model: null });
  });

  it('pushes forget to the backend', () => {
    pushForget('d8:31:34:aa:bb:cc');
    expect(api.deleteDevice).toHaveBeenCalledWith('d8:31:34:aa:bb:cc');
  });

  it('swallows a failed pull', async () => {
    vi.mocked(api.devices).mockRejectedValue(new Error('offline'));
    await expect(syncDevices()).resolves.toBeUndefined();
  });
});
