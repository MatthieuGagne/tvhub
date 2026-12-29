import { describe, expect, it } from 'vitest';
import { FALLBACK_TIMING, pressPostLaunchKey, runAction, runLaunch, verify, waitForChannel } from './launch';
import type { EcpAction, LaunchResult, Plan } from './api';
import { RokuError, RokuUnreachable, type RokuClient } from './roku';

function fakeRoku(script: { active: (string | null)[]; states: string[]; activeErrors?: number; mediaErrors?: number; keyError?: Error }) {
  const keys: string[] = [];
  const launches: string[] = [];
  const activeCalls: string[] = [];
  const mediaCalls: string[] = [];
  let a = 0, s = 0;
  let activeErrors = script.activeErrors ?? 0;
  let mediaErrors = script.mediaErrors ?? 0;
  const roku = {
    activeApp: async () => {
      activeCalls.push('');
      if (activeErrors > 0) { activeErrors--; throw new RokuUnreachable('transient'); }
      const id = script.active[Math.min(a++, script.active.length - 1)];
      return id ? { id, name: id } : null;
    },
    mediaPlayer: async () => {
      mediaCalls.push('');
      if (mediaErrors > 0) { mediaErrors--; throw new RokuUnreachable('transient'); }
      return { state: script.states[Math.min(s++, script.states.length - 1)], position_s: 10, duration_s: 100 };
    },
    keypress: async (k: string) => {
      if (script.keyError) throw script.keyError;
      keys.push(k);
    },
    launch: async (c: string) => { launches.push(c); },
  } as unknown as RokuClient;
  return { roku, keys, launches, activeCalls, mediaCalls };
}
const noSleep = async () => {};

const action = (over: Partial<EcpAction> & Pick<EcpAction, 'channel_id' | 'params' | 'post_launch'>): EcpAction => ({
  verify_delay_s: null,
  channel_timeout_s: FALLBACK_TIMING.channel_timeout_s,
  channel_poll_s: FALLBACK_TIMING.channel_poll_s,
  player_poll_s: FALLBACK_TIMING.player_poll_s,
  ...over,
});

describe('launch sequence', () => {
  it('waits until the channel is active', async () => {
    const { roku } = fakeRoku({ active: [null, null, '13'], states: ['close'] });
    expect(await waitForChannel(roku, '13', noSleep)).toBe(true);
  });

  it('gives up after 15 s of polls', async () => {
    const { roku } = fakeRoku({ active: [null], states: ['close'] });
    expect(await waitForChannel(roku, '13', noSleep)).toBe(false);
  });

  it('waitForChannel sleeps 0.5 s between 31 polls and tolerates query errors', async () => {
    const sleeps: number[] = [];
    const { roku } = fakeRoku({ active: ['13'], activeErrors: 1, states: ['close'] });
    expect(await waitForChannel(roku, '13', async (ms) => { sleeps.push(ms); })).toBe(true);
    expect(sleeps).toEqual([500]);
  });

  it('waitForChannel does not sleep after giving up', async () => {
    const sleeps: number[] = [];
    const { roku, activeCalls } = fakeRoku({ active: [null], states: ['close'] });
    expect(await waitForChannel(roku, '13', async (ms) => { sleeps.push(ms); })).toBe(false);
    expect(sleeps).toHaveLength(30);
    expect(sleeps.every((ms) => ms === 500)).toBe(true);
    expect(activeCalls).toHaveLength(31);
  });

  it('presses the key until the player leaves close', async () => {
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['close', 'close', 'play'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 }, noSleep);
    expect(keys).toEqual(['Select', 'Select']);
  });

  it('does not press when already playing', async () => {
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['play'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 }, noSleep);
    expect(keys).toEqual([]);
  });

  it('one attempt with retry_s 0 presses once and queries media-player twice', async () => {
    const { roku, keys, mediaCalls } = fakeRoku({ active: ['13'], states: ['close'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 }, noSleep);
    expect(keys).toEqual(['Select']);
    expect(mediaCalls).toHaveLength(2);
  });

  it('polls retry_s after each press and stops at max attempts', async () => {
    const sleeps: number[] = [];
    const { roku, keys, mediaCalls } = fakeRoku({ active: ['13'], states: ['close'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 5 }, async (ms) => { sleeps.push(ms); });
    expect(keys).toEqual(['Select', 'Select', 'Select']);
    expect(sleeps).toEqual([1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000, 1000]);
    expect(mediaCalls).toHaveLength(16);
  });

  it('polls until the player opens mid-attempt', async () => {
    const sleeps: number[] = [];
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['close', 'close', 'close', 'play'] });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 3, retry_s: 5 }, async (ms) => { sleeps.push(ms); });
    expect(keys).toEqual(['Select']);
    expect(sleeps).toEqual([1000, 1000, 1000]);
  });

  it('transient media-player error before and after the press still presses', async () => {
    const { roku, keys } = fakeRoku({ active: ['13'], states: ['play'], mediaErrors: 2 });
    await pressPostLaunchKey(roku, { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 }, noSleep);
    expect(keys).toEqual(['Select']);
  });

  it('runAction launches then runs the post-launch key', async () => {
    const { roku, keys, launches } = fakeRoku({ active: ['13'], states: ['close', 'play'] });
    await runAction(roku, action({ channel_id: '13', params: null, post_launch: { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 } }), noSleep);
    expect([launches, keys]).toEqual([['13'], ['Select']]);
  });

  it('runAction waits for channel then settles before pressing', async () => {
    const sleeps: number[] = [];
    const { roku, keys, launches } = fakeRoku({ active: [null, null, '13'], states: ['close', 'play'] });
    await runAction(roku, action({ channel_id: '13', params: { contentId: '1' }, post_launch: { key: 'Select', settle_s: 2, attempts: 3, retry_s: 0 } }), async (ms) => { sleeps.push(ms); });
    expect(launches).toEqual(['13']);
    expect(keys).toEqual(['Select']);
    expect(sleeps).toEqual([500, 500, 2000]);
  });

  it('runAction skips the key when the channel never activates', async () => {
    const sleeps: number[] = [];
    const { roku, keys } = fakeRoku({ active: [null], states: ['close'] });
    await runAction(roku, action({ channel_id: '13', params: null, post_launch: { key: 'Select', settle_s: 0, attempts: 3, retry_s: 0 } }), async (ms) => { sleeps.push(ms); });
    expect(keys).toEqual([]);
    expect(sleeps).toHaveLength(30);
  });

  it('runAction skips post-launch when there is no post_launch action', async () => {
    const { roku, keys, launches } = fakeRoku({ active: ['13'], states: ['play'] });
    await runAction(roku, action({ channel_id: '13', params: null, post_launch: null }), noSleep);
    expect(launches).toEqual(['13']);
    expect(keys).toEqual([]);
  });

  it('runAction swallows RokuError from pressing the key', async () => {
    const { roku, launches } = fakeRoku({ active: ['13'], states: ['play'], keyError: new RokuError('boom') });
    await expect(runAction(roku, action({ channel_id: '13', params: null, post_launch: { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 } }), noSleep)).resolves.toBeUndefined();
    expect(launches).toEqual(['13']);
  });

  it('verify ok only when channel active and playing', async () => {
    expect((await verify(fakeRoku({ active: ['13'], states: ['play'] }).roku, '13', noSleep)).ok).toBe(true);
    expect((await verify(fakeRoku({ active: ['12'], states: ['play'] }).roku, '13', noSleep)).ok).toBe(false);
  });

  it('verify accepts pause and buffer, rejects close and missing duration', async () => {
    expect((await verify(fakeRoku({ active: ['13'], states: ['pause'] }).roku, '13', noSleep)).ok).toBe(true);
    expect((await verify(fakeRoku({ active: ['13'], states: ['buffer'] }).roku, '13', noSleep)).ok).toBe(true);
    expect((await verify(fakeRoku({ active: ['13'], states: ['close'] }).roku, '13', noSleep)).ok).toBe(false);
  });

  it('verify reports position and duration when ok, null when not', async () => {
    const ok = await verify(fakeRoku({ active: ['13'], states: ['play'] }).roku, '13', noSleep);
    expect(ok).toEqual({ ok: true, position_s: 10, duration_s: 100 });
    const bad = await verify(fakeRoku({ active: ['12'], states: ['play'] }).roku, '13', noSleep);
    expect(bad).toEqual({ ok: false, position_s: null, duration_s: null });
  });

  it('verify sleeps VERIFY_DELAY_MS first and returns false when TV unreachable', async () => {
    const sleeps: number[] = [];
    const { roku } = fakeRoku({ active: ['13'], states: ['play'], activeErrors: 1 });
    const res = await verify(roku, '13', async (ms) => { sleeps.push(ms); });
    expect(sleeps).toEqual([FALLBACK_TIMING.verify_delay_s * 1000]);
    expect(res).toEqual({ ok: false, position_s: null, duration_s: null });
  });
});

const plan: Plan = {
  service_id: 'tubi',
  service_name: 'Tubi',
  kind: 'deep_link',
  channel_id: '13',
  content_id: null,
  media_type: null,
  post_launch_key: null,
  link_source: null,
};

describe('action timings and runLaunch', () => {
  it('waitForChannel uses the timing supplied by the action', async () => {
    const sleeps: number[] = [];
    const { roku, activeCalls } = fakeRoku({ active: [null, '13'], states: ['close'] });
    expect(
      await waitForChannel(roku, '13', async (ms) => { sleeps.push(ms); }, {
        channelTimeoutMs: 1000,
        channelPollMs: 250,
      }),
    ).toBe(true);
    expect(sleeps).toEqual([250]);
    expect(activeCalls).toHaveLength(2);
  });

  it('verify uses the verify delay supplied by the action', async () => {
    const sleeps: number[] = [];
    const { roku } = fakeRoku({ active: ['13'], states: ['play'] });
    await verify(roku, '13', async (ms) => { sleeps.push(ms); }, { verifyDelayMs: 1234 });
    expect(sleeps).toEqual([1234]);
  });

  it('runAction feeds the action timings into the channel and player polls', async () => {
    const sleeps: number[] = [];
    const { roku, keys } = fakeRoku({ active: [null, '13'], states: ['close', 'play'] });
    await runAction(
      roku,
      action({
        channel_id: '13',
        params: null,
        post_launch: { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 },
        channel_timeout_s: 2,
        channel_poll_s: 0.25,
        player_poll_s: 0.1,
      }),
      async (ms) => { sleeps.push(ms); },
    );
    expect(keys).toEqual(['Select']);
    expect(sleeps).toEqual([250]);
  });

  it('runLaunch runs the action and returns null without a session', async () => {
    const { roku, keys, launches } = fakeRoku({ active: ['13'], states: ['close', 'play'] });
    const res: LaunchResult = {
      plan,
      session_id: null,
      action: action({
        channel_id: '13',
        params: null,
        post_launch: { key: 'Select', settle_s: 0, attempts: 1, retry_s: 0 },
      }),
    };
    expect(await runLaunch(roku, res, noSleep)).toBeNull();
    expect([launches, keys]).toEqual([['13'], ['Select']]);
  });

  it('runLaunch verifies and returns the check when there is a session', async () => {
    const { roku } = fakeRoku({ active: ['13'], states: ['play'] });
    const res: LaunchResult = {
      plan,
      session_id: 5,
      action: action({
        channel_id: '13',
        params: null,
        post_launch: null,
        verify_delay_s: 2,
      }),
    };
    expect(await runLaunch(roku, res, noSleep)).toEqual({ ok: true, position_s: 10, duration_s: 100 });
  });
});
