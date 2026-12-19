import type { EcpAction, PostLaunch } from './api';
import { RokuError, type RokuClient } from './roku';

export type Sleep = (ms: number) => Promise<void>;
export const VERIFY_DELAY_MS = 8000;
const POLL_MS = 500;
const CHANNEL_TIMEOUT_MS = 15_000;
const PLAYER_POLL_MS = 1000;
const PLAYING = new Set(['play', 'pause', 'buffer']);

export async function waitForChannel(roku: RokuClient, channelId: string, sleep: Sleep): Promise<boolean> {
  const polls = Math.round(CHANNEL_TIMEOUT_MS / POLL_MS);
  for (let i = 0; i <= polls; i++) {
    const active = await roku.activeApp().catch(() => null);
    if (active?.id === channelId) return true;
    if (i < polls) await sleep(POLL_MS);
  }
  return false;
}

export async function pressPostLaunchKey(roku: RokuClient, p: PostLaunch, sleep: Sleep): Promise<void> {
  const state = async () => (await roku.mediaPlayer().catch(() => null))?.state;
  const initial = await state();
  if (initial !== undefined && initial !== 'close') return;
  const polls = p.retry_s > 0 ? Math.max(1, Math.ceil((p.retry_s * 1000) / PLAYER_POLL_MS)) : 1;
  for (let a = 0; a < p.attempts; a++) {
    await roku.keypress(p.key);
    for (let i = 0; i < polls; i++) {
      if (p.retry_s > 0) await sleep(PLAYER_POLL_MS);
      const s = await state();
      if (s !== undefined && s !== 'close') return;
    }
  }
}

export async function runAction(roku: RokuClient, a: EcpAction, sleep: Sleep): Promise<void> {
  await roku.launch(a.channel_id, a.params);
  if (!a.post_launch) return;
  try {
    if (!(await waitForChannel(roku, a.channel_id, sleep))) return;
    if (a.post_launch.settle_s) await sleep(a.post_launch.settle_s * 1000);
    await pressPostLaunchKey(roku, a.post_launch, sleep);
  } catch (e) {
    if (!(e instanceof RokuError)) throw e;
    console.warn('post-launch key failed', e);
  }
}

export async function verify(roku: RokuClient, channelId: string, sleep: Sleep) {
  await sleep(VERIFY_DELAY_MS);
  try {
    const [active, media] = [await roku.activeApp(), await roku.mediaPlayer()];
    const ok = active?.id === channelId && PLAYING.has(media.state);
    return { ok, position_s: ok ? media.position_s : null, duration_s: ok ? media.duration_s : null };
  } catch {
    return { ok: false, position_s: null, duration_s: null };
  }
}
