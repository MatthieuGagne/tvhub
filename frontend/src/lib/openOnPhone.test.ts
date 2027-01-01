import { beforeEach, describe, expect, it, vi } from 'vitest';

const appLauncherMock = vi.hoisted(() => ({ openUrl: vi.fn() }));
vi.mock('@capacitor/app-launcher', () => ({ AppLauncher: appLauncherMock }));

import { openOnPhone } from './openOnPhone';

describe('openOnPhone', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('opens the service URL via AppLauncher', async () => {
    appLauncherMock.openUrl.mockResolvedValue({ completed: true });
    await openOnPhone('https://www.primevideo.com/detail/foo');
    expect(appLauncherMock.openUrl).toHaveBeenCalledWith({ url: 'https://www.primevideo.com/detail/foo' });
  });

  it('throws when nothing could open the URL', async () => {
    appLauncherMock.openUrl.mockResolvedValue({ completed: false });
    await expect(openOnPhone('https://x')).rejects.toThrow('Nothing on this phone could open the link.');
  });
});
