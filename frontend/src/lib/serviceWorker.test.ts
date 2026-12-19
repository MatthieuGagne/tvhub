import { afterEach, describe, expect, it, vi } from 'vitest';
import { setUpServiceWorker } from './serviceWorker';

function stubWorkers(controlled: boolean) {
  const unregister = vi.fn().mockResolvedValue(true);
  const sw = {
    register: vi.fn().mockResolvedValue({}),
    getRegistrations: vi.fn().mockResolvedValue([{ unregister }]),
    controller: controlled ? {} : null,
  };
  vi.stubGlobal('navigator', { serviceWorker: sw });
  const store = { keys: vi.fn().mockResolvedValue(['tvhub-shell-v1']), delete: vi.fn().mockResolvedValue(true) };
  vi.stubGlobal('caches', store);
  return { sw, unregister, store };
}

afterEach(() => vi.unstubAllGlobals());

describe('setUpServiceWorker', () => {
  it('registers the worker on the web', async () => {
    const { sw, unregister } = stubWorkers(false);
    await setUpServiceWorker(false);
    expect(sw.register).toHaveBeenCalledWith('/sw.js');
    expect(unregister).not.toHaveBeenCalled();
  });

  it('removes an old worker and its cached API responses in the native app, then reloads once', async () => {
    const { sw, unregister, store } = stubWorkers(true);
    const reload = vi.fn();
    await setUpServiceWorker(true, reload);
    expect(sw.register).not.toHaveBeenCalled();
    expect(unregister).toHaveBeenCalled();
    expect(store.delete).toHaveBeenCalledWith('tvhub-shell-v1');
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload a native page no worker controls', async () => {
    stubWorkers(false);
    const reload = vi.fn();
    await setUpServiceWorker(true, reload);
    expect(reload).not.toHaveBeenCalled();
  });
});
