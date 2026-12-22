import { describe, expect, it } from 'vitest';
import type { OpenSession } from './api';
import { clock, deriveNow, PROGRESS_EVERY_MS, progressDue, statusLabel, type TvNow } from './nowPlaying';

const NOW = Date.UTC(2026, 11, 19, 20, 0, 0);

const session = (over: Partial<OpenSession> = {}): OpenSession => ({
  id: 1,
  film_id: 7,
  service_id: 'tubi',
  plan: 'open',
  status: 'playing',
  started_at: '2026-12-19T19:00:00+00:00',
  last_position_s: null,
  duration_s: null,
  launch_check: 'ok',
  manual: 0,
  title: 'Heat',
  poster_url: null,
  year: 1995,
  runtime: null,
  channel_id: '41468',
  library: { my_entry: null, playlists: [] },
  ...over,
});

const tvNow = (over: Partial<TvNow> = {}): TvNow => ({
  app: { id: '41468', name: 'Tubi' },
  state: 'play',
  position_s: 600,
  duration_s: 6000,
  ...over,
});

const PRIME = { id: '13', name: 'Prime Video' };

describe('deriveNow', () => {
  it('matches the open session on the active channel', () => {
    const v = deriveNow(tvNow(), { open: session(), continue_watching: [] }, ['41468'], NOW);
    expect(v.matched).toBe(true);
    expect(v.can_attach).toBe(false);
  });

  it('does not match a session started on another app, and offers attach there', () => {
    const v = deriveNow(tvNow({ app: PRIME }), { open: session(), continue_watching: [] }, ['41468', '13'], NOW);
    expect(v.matched).toBe(false);
    expect(v.can_attach).toBe(true);
  });

  it('keeps attach for a hand-matched session so a wrong match can be replaced', () => {
    const v = deriveNow(tvNow(), { open: session({ manual: 1 }), continue_watching: [] }, ['41468'], NOW);
    expect(v.matched).toBe(true);
    expect(v.can_attach).toBe(true);
  });

  it('offers attach only on a subscribed app', () => {
    expect(deriveNow(tvNow({ app: PRIME }), null, ['41468'], NOW).can_attach).toBe(false);
    expect(deriveNow(tvNow({ app: null }), null, ['41468'], NOW).can_attach).toBe(false);
  });

  it('computes remaining time and the end clock while playing', () => {
    const v = deriveNow(tvNow(), null, [], NOW);
    expect(v.remaining_s).toBe(5400);
    expect(Math.abs((v.ends_at?.getTime() ?? 0) - (NOW + 5_400_000))).toBeLessThan(1000);
  });

  it('keeps remaining time but hides the end clock unless playing', () => {
    for (const state of ['pause', 'buffer']) {
      const v = deriveNow(tvNow({ state }), null, [], NOW);
      expect(v.remaining_s).toBe(5400);
      expect(v.ends_at).toBeNull();
    }
  });

  it('has no remaining time without a duration', () => {
    expect(deriveNow(tvNow({ duration_s: null }), null, [], NOW).remaining_s).toBeNull();
    expect(deriveNow(tvNow({ duration_s: 0 }), null, [], NOW).remaining_s).toBeNull();
  });

  it('flags media only for play, pause and buffer', () => {
    expect(deriveNow(tvNow({ state: 'buffer' }), null, [], NOW).media).toBe(true);
    expect(deriveNow(tvNow({ state: 'close' }), null, [], NOW).media).toBe(false);
    expect(deriveNow(null, null, [], NOW).media).toBe(false);
  });

  it('has no media without an active app even while buffering', () => {
    const v = deriveNow(
      tvNow({ app: null, state: 'buffer', position_s: null, duration_s: 15 }),
      { open: null, continue_watching: [] },
      [],
      NOW,
    );
    expect(v.media).toBe(false);
  });

  it('preselects Finished once the session is 90% through', () => {
    const open = session({ last_position_s: 5400, duration_s: 6000 });
    expect(deriveNow(null, { open, continue_watching: [] }, [], NOW).nearFinished).toBe(true);
    expect(
      deriveNow(null, { open: session({ last_position_s: 5399, duration_s: 6000 }), continue_watching: [] }, [], NOW)
        .nearFinished,
    ).toBe(false);
  });

  it('falls back to the film runtime when the TV reports no duration', () => {
    const open = session({ last_position_s: 5400, duration_s: null, runtime: 100 }); // 6000 s film
    expect(deriveNow(null, { open, continue_watching: [] }, [], NOW).nearFinished).toBe(true);
  });

  it('preselects nothing without a position or any duration', () => {
    const none = session({ last_position_s: null, duration_s: null, runtime: null });
    expect(deriveNow(null, { open: none, continue_watching: [] }, [], NOW).nearFinished).toBe(false);
    expect(
      deriveNow(null, { open: session({ last_position_s: 100, duration_s: null, runtime: null }), continue_watching: [] }, [], NOW)
        .nearFinished,
    ).toBe(false);
  });

  it('reads the live TV position for a matched session', () => {
    const open = session({ last_position_s: 100, duration_s: 6000, channel_id: '41468' });
    const v = deriveNow(tvNow({ position_s: 5900, duration_s: 6000 }), { open, continue_watching: [] }, ['41468'], NOW);
    expect(v.matched).toBe(true);
    expect(v.nearFinished).toBe(true);
  });
});

describe('ads', () => {
  const tubi = { id: '41468', name: 'Tubi' };
  const film = session({ channel_id: '41468', runtime: 91 });
  const sessions = { open: film, continue_watching: [] };

  it('a matched short stream is an ad', () => {
    const v = deriveNow({ app: tubi, state: 'play', position_s: 2, duration_s: 22 }, sessions, ['41468'], NOW);
    expect(v.ad).toBe(true);
    expect(v.ends_at).toBeNull();
    expect(v.remaining_s).toBe(20);
  });

  it('the film itself is not an ad', () => {
    const v = deriveNow({ app: tubi, state: 'play', position_s: 14, duration_s: 5449 }, sessions, ['41468'], NOW);
    expect(v.ad).toBe(false);
    expect(v.ends_at).not.toBeNull();
  });

  it('unknown runtime never flags an ad', () => {
    const open = session({ channel_id: '41468', runtime: null });
    const v = deriveNow({ app: tubi, state: 'play', position_s: 2, duration_s: 22 }, { open, continue_watching: [] }, ['41468'], NOW);
    expect(v.ad).toBe(false);
  });

  it('an unmatched app never flags an ad', () => {
    const v = deriveNow({ app: { id: '13', name: 'Prime Video' }, state: 'play', position_s: 2, duration_s: 22 }, sessions, ['41468', '13'], NOW);
    expect(v.ad).toBe(false);
  });
});

describe('statusLabel', () => {
  const label = (tv: TvNow | null, standby = false) =>
    statusLabel(deriveNow(tv, { open: session(), continue_watching: [] }, [], NOW), standby);

  it('reads Open for an app that is open but not playing, even with a session open', () => {
    expect(label(tvNow({ state: 'stop', position_s: null, duration_s: null }))).toBe('Open');
  });

  it('names the playback state', () => {
    expect(label(tvNow())).toBe('Playing');
    expect(label(tvNow({ state: 'pause' }))).toBe('Paused');
  });

  it('reads Home with no app open', () => {
    expect(label(tvNow({ app: null, state: 'close' }))).toBe('Home');
  });

  it('tells standby from unreachable when the TV gives no reading', () => {
    expect(label(null, true)).toBe('Standby');
    expect(label(null)).toBe('Unreachable');
  });

  it('reads Ad for a matched short stream', () => {
    const v = deriveNow(tvNow({ duration_s: 60 }), { open: session({ runtime: 120 }), continue_watching: [] }, [], NOW);
    expect(statusLabel(v, false)).toBe('Ad');
  });
});

describe('progressDue', () => {
  const mark = { at: NOW, state: 'play', sessionId: 1 };

  it('sends the first report and none again within 30 s', () => {
    expect(progressDue(null, 1, 'play', NOW)).toBe(true);
    expect(progressDue(mark, 1, 'play', NOW + PROGRESS_EVERY_MS - 1)).toBe(false);
    expect(progressDue(mark, 1, 'play', NOW + PROGRESS_EVERY_MS)).toBe(true);
  });

  it('sends at once on a state change or another session', () => {
    expect(progressDue(mark, 1, 'pause', NOW + 1)).toBe(true);
    expect(progressDue(mark, 2, 'play', NOW + 1)).toBe(true);
  });

  it('never sends outside play and pause', () => {
    expect(progressDue(null, 1, 'buffer', NOW)).toBe(false);
    expect(progressDue(null, 1, 'close', NOW)).toBe(false);
  });
});

describe('clock', () => {
  it('formats minutes and hours', () => {
    expect(clock(65)).toBe('1:05');
    expect(clock(3725)).toBe('1:02:05');
  });
});
