import type { EcpAction, LaunchResult, PostLaunch } from './api';
import { RokuError, type RokuClient } from './roku';

export type Sleep = (ms: number) => Promise<void>;

/** Fallbacks for one release, used only when an older backend omits the action timing fields. */
export const FALLBACK_TIMING = {
  verify_delay_s: 8,
  channel_timeout_s: 15,
  channel_poll_s: 0.5,
  player_poll_s: 1,
};

type Timing = {
  verifyDelayMs: number;
  channelTimeoutMs: number;
  channelPollMs: number;
  playerPollMs: number;
};

const DEFAULT_TIMING: Timing = {
  verifyDelayMs: FALLBACK_TIMING.verify_delay_s * 1000,
  channelTimeoutMs: FALLBACK_TIMING.channel_timeout_s * 1000,
  channelPollMs: FALLBACK_TIMING.channel_poll_s * 1000,
  playerPollMs: FALLBACK_TIMING.player_poll_s * 1000,
};

export function timingOf(a: EcpAction): Timing {
  return {
    verifyDelayMs: (a.verify_delay_s ?? FALLBACK_TIMING.verify_delay_s) * 1000,
    channelTimeoutMs: (a.channel_timeout_s ?? FALLBACK_TIMING.channel_timeout_s) * 1000,
    channelPollMs: (a.channel_poll_s ?? FALLBACK_TIMING.channel_poll_s) * 1000,
    playerPollMs: (a.player_poll_s ?? FALLBACK_TIMING.player_poll_s) * 1000,
  };
}

const PLAYING = new Set(['play', 'pause', 'buffer']);

export async function waitForChannel(
  roku: RokuClient,
  channelId: string,
  sleep: Sleep,
  timing: Pick<Timing, 'channelTimeoutMs' | 'channelPollMs'> = DEFAULT_TIMING,
): Promise<boolean> {
  const polls = Math.round(timing.channelTimeoutMs / timing.channelPollMs);
  for (let i = 0; i <= polls; i++) {
    const active = await roku.activeApp().catch(() => null);
    if (active?.id === channelId) return true;
    if (i < polls) await sleep(timing.channelPollMs);
  }
  return false;
}

export async function pressPostLaunchKey(
  roku: RokuClient,
  p: PostLaunch,
  sleep: Sleep,
  playerPollMs: number = DEFAULT_TIMING.playerPollMs,
): Promise<void> {
  const state = async () => (await roku.mediaPlayer().catch(() => null))?.state;
  const initial = await state();
  if (initial !== undefined && initial !== 'close') return;
  const polls = p.retry_s > 0 ? Math.max(1, Math.ceil((p.retry_s * 1000) / playerPollMs)) : 1;
  for (let a = 0; a < p.attempts; a++) {
    await roku.keypress(p.key);
    for (let i = 0; i < polls; i++) {
      if (p.retry_s > 0) await sleep(playerPollMs);
      const s = await state();
      if (s !== undefined && s !== 'close') return;
    }
  }
}

export async function runAction(roku: RokuClient, a: EcpAction, sleep: Sleep): Promise<void> {
  const timing = timingOf(a);
  await roku.launch(a.channel_id, a.params);
  if (!a.post_launch) return;
  try {
    if (!(await waitForChannel(roku, a.channel_id, sleep, timing))) return;
    if (a.post_launch.settle_s) await sleep(a.post_launch.settle_s * 1000);
    await pressPostLaunchKey(roku, a.post_launch, sleep, timing.playerPollMs);
  } catch (e) {
    if (!(e instanceof RokuError)) throw e;
    console.warn('post-launch key failed', e);
  }
}

export async function runLaunch(roku: RokuClient, res: LaunchResult, sleep: Sleep) {
  const action = res.action;
  if (!action) return null;
  await runAction(roku, action, sleep);
  if (res.session_id == null) return null;
  return verify(roku, action.channel_id, sleep, timingOf(action));
}

export async function verify(
  roku: RokuClient,
  channelId: string,
  sleep: Sleep,
  timing: Pick<Timing, 'verifyDelayMs'> = DEFAULT_TIMING,
) {
  await sleep(timing.verifyDelayMs);
  try {
    const [active, media] = [await roku.activeApp(), await roku.mediaPlayer()];
    const ok = active?.id === channelId && PLAYING.has(media.state);
    return { ok, position_s: ok ? media.position_s : null, duration_s: ok ? media.duration_s : null };
  } catch {
    return { ok: false, position_s: null, duration_s: null };
  }
}
