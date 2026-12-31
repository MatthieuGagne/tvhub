import { ApiError } from './api';

/** Same as the backend's REFRESH_TIMEOUT: a build still running after this was interrupted. */
export const POLL_LIMIT_MS = 15 * 60_000;
const POLL_EVERY_MS = 1500;

export type WaitOutcome = 'done' | 'gave_up' | 'cancelled';

const wall = { now: () => Date.now(), sleep: (ms: number) => new Promise<void>((r) => setTimeout(r, ms)) };

/**
 * Poll `load` until its reply is no longer `running`. A poll that times out or can't reach the
 * server is retried: a busy backend once held one past the app's timeout and the screen stopped
 * waiting with the old feed (#240). Any other error ends the wait.
 */
export async function waitUntilDone(
  load: () => Promise<{ status: string | null } | null | undefined>,
  clock = wall,
  isCancelled?: () => boolean,
): Promise<WaitOutcome> {
  const start = clock.now();
  while (clock.now() - start < POLL_LIMIT_MS) {
    if (isCancelled?.()) return 'cancelled';
    try {
      if ((await load())?.status !== 'running') return 'done';
    } catch (e) {
      if (!(e instanceof ApiError && e.code === 'server_unreachable')) throw e;
    }
    await clock.sleep(POLL_EVERY_MS);
  }
  return isCancelled?.() ? 'cancelled' : 'gave_up';
}
