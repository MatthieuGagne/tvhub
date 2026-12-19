import type { CurrentSessions, NowPlaying, Session } from './api';

/** TV state only; the film comes from the session, never from the TV. */
export type TvNow = Pick<NowPlaying, 'app' | 'state' | 'position_s' | 'duration_s'>;

export type NowView = {
  tv: TvNow | null;
  open: Session | null;
  resume: Session | null;
  /** The open session is what the TV shows. */
  matched: boolean;
  /** The TV reports media: playing, paused or buffering. */
  media: boolean;
  remaining_s: number | null;
  /** Only while playing: paused or buffering, it keeps moving. */
  ends_at: Date | null;
  /** "What's this?" is available: nothing matched and the app is a subscribed service. */
  can_attach: boolean;
};

export const STATE_LABEL: Record<string, string> = { play: 'Playing', pause: 'Paused', buffer: 'Buffering' };
export const PROGRESS_EVERY_MS = 30_000;
export type ProgressMark = { at: number; state: string; sessionId: number };

export function deriveNow(
  tv: TvNow | null,
  sessions: CurrentSessions | null,
  subscribed: readonly string[],
  nowMs: number,
): NowView {
  const open = sessions?.open ?? null;
  const app = tv?.app ?? null;
  const matched = open !== null && app !== null && open.channel_id === app.id;
  const remaining_s =
    tv?.position_s != null && tv.duration_s ? Math.max(0, tv.duration_s - tv.position_s) : null;
  return {
    tv,
    open,
    resume: sessions?.resume ?? null,
    matched,
    media: tv !== null && Object.hasOwn(STATE_LABEL, tv.state),
    remaining_s,
    ends_at: remaining_s !== null && tv?.state === 'play' ? new Date(nowMs + remaining_s * 1000) : null,
    can_attach: !matched && app !== null && subscribed.includes(app.id),
  };
}

/** Whether a matched session's position should be written back now. */
export function progressDue(last: ProgressMark | null, sessionId: number, state: string, nowMs: number): boolean {
  if (state !== 'play' && state !== 'pause') return false;
  if (last === null || last.sessionId !== sessionId || last.state !== state) return true;
  return nowMs - last.at >= PROGRESS_EVERY_MS;
}

export function clock(s: number): string {
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = String(s % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`;
}

export function clockTime(d: Date): string {
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}
