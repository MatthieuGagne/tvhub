import { afterEach, describe, expect, it, vi } from 'vitest';
import { retireServiceWorker } from './retireServiceWorker';

function stubWorkers(controlled: boolean) {
  const unregister = vi.fn().mockResolvedValue(true);
  vi.stubGlobal('navigator', {
    serviceWorker: { getRegistrations: vi.fn().mockResolvedValue([{ unregister }]), controller: controlled ? {} : null },
  });
  const store = { keys: vi.fn().mockResolvedValue(['tvhub-shell-v1']), delete: vi.fn().mockResolvedValue(true) };
  vi.stubGlobal('caches', store);
  return { unregister, store };
}

afterEach(() => vi.unstubAllGlobals());

describe('retireServiceWorker', () => {
  it('removes an old worker and its cached responses, then reloads once', async () => {
    const { unregister, store } = stubWorkers(true);
    const reload = vi.fn();
    await retireServiceWorker(reload);
    expect(unregister).toHaveBeenCalled();
    expect(store.delete).toHaveBeenCalledWith('tvhub-shell-v1');
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload a page no worker controls', async () => {
    stubWorkers(false);
    const reload = vi.fn();
    await retireServiceWorker(reload);
    expect(reload).not.toHaveBeenCalled();
  });
});
