import type { CurrentSessions, NowPlaying, OpenSession, Session } from './api';

/** TV state only; the film comes from the session, never from the TV. */
export type TvNow = NowPlaying;

export type NowView = {
  tv: TvNow | null;
  open: OpenSession | null;
  /** The open session is what the TV shows. */
  matched: boolean;
  /** The open session is ≥ 90% through: "Finished" is preselected, never auto-logged. */
  nearFinished: boolean;
  /** The matched stream is far shorter than the film: an ad is playing. */
  ad: boolean;
  /** The TV reports media from an active app: playing, paused or buffering. */
  media: boolean;
  remaining_s: number | null;
  /** Only while playing: paused or buffering, it keeps moving. */
  ends_at: Date | null;
  /** "Match a film" is available on a subscribed app, unless tvhub launched what's matched there. */
  can_attach: boolean;
};

export const STATE_LABEL: Record<string, string> = { play: 'Playing', pause: 'Paused', buffer: 'Buffering' };
export const AD_LABEL = 'Ad';
export const PROGRESS_EVERY_MS = 30_000;

/** The one TV status line shown by both the Now Playing strip and the Now Playing screen. */
export function statusLabel(v: NowView, standby: boolean): string {
  if (v.ad) return AD_LABEL;
  if (v.tv === null) return standby ? 'Standby' : 'Unreachable';
  if (v.tv.app === null) return 'Home';
  return STATE_LABEL[v.tv.state] ?? 'Open';
}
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
  const runtime_s = open?.runtime ? open.runtime * 60 : null;
  const ad = matched && runtime_s !== null && !!tv?.duration_s && tv.duration_s < runtime_s / 2;
  const remaining_s =
    tv?.position_s != null && tv.duration_s ? Math.max(0, tv.duration_s - tv.position_s) : null;
  return {
    tv,
    open,
    matched,
    ad,
    nearFinished: isNearFinished(open, tv, matched),
    media: tv !== null && tv.app !== null && Object.hasOwn(STATE_LABEL, tv.state),
    remaining_s,
    ends_at: remaining_s !== null && tv?.state === 'play' && !ad ? new Date(nowMs + remaining_s * 1000) : null,
    can_attach: (!matched || open?.manual === 1) && app !== null && subscribed.includes(app.id),
  };
}

/** The open session is ≥ 90% through; Prime reports no duration, so the film's runtime stands in. */
export function isNearFinished(session: Session | null, tv: TvNow | null, matched: boolean): boolean {
  if (session === null) return false;
  const runtime_s = session.runtime ? session.runtime * 60 : null;
  let pos: number | null;
  let dur: number | null;
  if (matched && tv?.position_s != null) {
    pos = tv.position_s;
    dur = tv.duration_s ?? runtime_s;
  } else {
    pos = session.last_position_s;
    dur = session.duration_s ?? runtime_s;
  }
  if (pos === null || dur === null || dur <= 0) return false;
  return pos >= 0.9 * dur;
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
