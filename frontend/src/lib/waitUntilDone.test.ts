import { describe, expect, it } from 'vitest';
import { ApiError } from './api';
import { POLL_LIMIT_MS, waitUntilDone } from './waitUntilDone';

/** A fake clock: sleeping advances it, so the time limit is reached without waiting. */
function clock() {
  let t = 0;
  return { now: () => t, sleep: async (ms: number) => void (t += ms) };
}

describe('waitUntilDone', () => {
  it('stops at the first reply that is not running', async () => {
    const replies = ['running', 'running', 'ok'];
    let calls = 0;
    const load = async () => ({ status: replies[calls++] });
    expect(await waitUntilDone(load, clock())).toBe('done');
    expect(calls).toBe(3);
  });

  it('keeps waiting through a timed-out poll (#240)', async () => {
    const replies: (string | Error)[] = ['running', new ApiError(0, 'server_unreachable', 'timed out'), 'ok'];
    let calls = 0;
    const load = async () => {
      const r = replies[calls++];
      if (r instanceof Error) throw r;
      return { status: r };
    };
    expect(await waitUntilDone(load, clock())).toBe('done');
    expect(calls).toBe(3);
  });

  it('rethrows any other error', async () => {
    const load = async () => {
      throw new ApiError(500, 'internal', 'boom');
    };
    await expect(waitUntilDone(load, clock())).rejects.toThrow('boom');
  });

  it('gives up after the time limit, well past the old 4 minute cap', async () => {
    const c = clock();
    const load = async () => ({ status: 'running' });
    expect(await waitUntilDone(load, c)).toBe('gave_up');
    expect(c.now()).toBeGreaterThanOrEqual(POLL_LIMIT_MS);
    expect(POLL_LIMIT_MS).toBeGreaterThan(4 * 60_000);
  });

  it('stops with cancelled when the screen goes away mid-poll', async () => {
    const c = clock();
    let cancelled = false;
    let calls = 0;
    const load = async () => {
      calls++;
      if (calls >= 2) cancelled = true; // the screen leaves after the first poll
      return { status: 'running' };
    };
    expect(await waitUntilDone(load, c, () => cancelled)).toBe('cancelled');
    expect(calls).toBe(2);
  });
});
