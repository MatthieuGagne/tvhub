import { beforeEach, describe, expect, it, vi } from 'vitest';

const isNativeMock = vi.hoisted(() => vi.fn<() => boolean>());
vi.mock('./platform', () => ({ isNative: isNativeMock }));

vi.mock('./nowPlaying', () => ({
  deriveNow: () => ({}),
  progressDue: () => false,
}));

const tvMock = vi.hoisted(() => ({ status: vi.fn(), nowPlaying: vi.fn(), currentIp: vi.fn(() => null) }));
vi.mock('./tv', () => ({ tv: tvMock }));

vi.mock('./mediaControls', () => ({ syncMediaControls: vi.fn(), updateMediaControls: vi.fn() }));

vi.mock('./api', () => ({
  api: { health: vi.fn(), currentSessions: vi.fn(), remoteContext: vi.fn() },
  describe: (e: unknown) => String(e),
}));

import { api } from './api';
import { nowPlaying } from './nowPlayingStore.svelte';

describe('nowPlayingStore.tvDown', () => {
  beforeEach(() => {
    nowPlaying.tvStatus = null;
    nowPlaying.serverWakeable = false;
    nowPlaying.serverWaking = false;
  });

  it.each([
    ['connected', false],
    ['standby', true],
    ['unreachable', true],
    ['control_disabled', true],
    ['remote', true],
  ] as const)('browser mode: %s → tvDown %s', (status, down) => {
    isNativeMock.mockReturnValue(false);
    nowPlaying.tvStatus = status;
    expect(nowPlaying.tvDown).toBe(down);
  });

  it('native mode: standby and not_set are down, connected is not', () => {
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = 'connected';
    expect(nowPlaying.tvDown).toBe(false);
    nowPlaying.tvStatus = 'standby';
    expect(nowPlaying.tvDown).toBe(true);
    nowPlaying.tvStatus = 'not_set';
    expect(nowPlaying.tvDown).toBe(true);
  });

  it('browser pollTv records the server wake state', async () => {
    isNativeMock.mockReturnValue(false);
    vi.mocked(api.health).mockResolvedValue({ tv: 'unreachable', wakeable: true, waking: true, wake_error: null });
    await nowPlaying.pollTv();
    expect(nowPlaying.tvStatus).toBe('unreachable');
    expect(nowPlaying.serverWakeable).toBe(true);
    expect(nowPlaying.serverWaking).toBe(true);
  });

  it('after a resume (invalidateTv), the first probe commits immediately', async () => {
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = 'connected';
    nowPlaying.invalidateTv(); // resume: drop the stale status before the fresh check answers
    expect(nowPlaying.tvStatus).toBeNull();
    tvMock.status.mockResolvedValue('unreachable');
    await nowPlaying.pollTv();
    // No two-probe hold after an invalidate: "Open on phone" appears on the first answer when really away.
    expect(nowPlaying.tvStatus).toBe('unreachable');
  });

  it('holds a reachable status for one poll before flipping to unreachable', async () => {
    isNativeMock.mockReturnValue(true);
    nowPlaying.invalidateTv();
    nowPlaying.tvStatus = 'connected';
    tvMock.status.mockResolvedValue('unreachable');
    await nowPlaying.pollTv();
    expect(nowPlaying.tvStatus).toBe('connected'); // one failed probe is not enough
    await nowPlaying.pollTv();
    expect(nowPlaying.tvStatus).toBe('unreachable'); // a second consecutive failure confirms
  });
});
