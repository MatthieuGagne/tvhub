import { api, describe, type CurrentSessions, type TvState } from './api';
import { syncMediaControls, updateMediaControls } from './mediaControls';
import { deriveNow, progressDue, type NowView, type ProgressMark, type TvNow } from './nowPlaying';
import { isNative } from './platform';
import { tv, type TvStatus } from './tv';
import { isOnMobileData } from './network';

/** The phone talks to the TV itself; the browser asks the backend, which may only reach it remotely. */
export type HeaderTv = TvState | TvStatus;

const TV_POLL_MS = 2000;
const SESSIONS_POLL_MS = 10_000;

class NowPlayingStore {
  tvNow = $state<TvNow | null>(null);
  sessions = $state<CurrentSessions | null>(null);
  /** null until the first check answers. */
  tvStatus = $state<HeaderTv | null>(null);
  /** The status check itself failed (backend unreachable, bad token). */
  statusError = $state<string | null>(null);
  /** The server can wake the TV (browser): direct mode and (reachable now, or a known MAC for WoL). */
  serverWakeable = $state(false);
  /** A wake is in flight on the server (browser). */
  serverWaking = $state(false);
  /** The last wake's failure reason (browser), shown in the banner until the next wake. */
  serverWakeError = $state<string | null>(null);
  /** Timestamp of the last successful status check, for the "Unknown, last checked …" label while offline. */
  lastChecked = $state<number | null>(null);
  /** The phone talks to the TV directly; the browser asks the backend. Either way every non-connected
   *  state (standby, unreachable, control_disabled, remote/not_set) is down. */
  tvDown = $derived(this.tvStatus !== null && this.tvStatus !== 'connected');
  sessionsError = $state<string | null>(null);
  now = $state(Date.now());
  view: NowView = $derived(deriveNow(this.tvNow, this.sessions, this.now));

  #users = 0;
  #timers: ReturnType<typeof setInterval>[] = [];
  #mark: ProgressMark | null = null;
  #confirmUnreachable = false;

  /** Start polling while at least one component is mounted; returns the cleanup for `onMount`. */
  start(): () => void {
    if (this.#users++ === 0) {
      void this.pollTv();
      void this.refreshSessions();
      this.#timers = [
        setInterval(() => void this.pollTv(), TV_POLL_MS),
        setInterval(() => void this.refreshSessions(), SESSIONS_POLL_MS),
      ];
      document.addEventListener('visibilitychange', this.#onVisible);
    }
    return () => {
      if (--this.#users > 0) return;
      this.#timers.forEach(clearInterval);
      this.#timers = [];
      document.removeEventListener('visibilitychange', this.#onVisible);
    };
  }

  /** Drop the last status so nothing acts on it before a fresh check answers (resume, device change). */
  invalidateTv(): void {
    this.tvStatus = null;
    this.#confirmUnreachable = false;
  }

  #onVisible = () => {
    if (document.hidden) return;
    this.invalidateTv();
    void this.pollTv();
    void this.refreshSessions();
  };

  /** One check feeds every screen: the header, the strip and Now Playing read the same status. */
  async pollTv() {
    if (document.hidden) return;
    // Mobile data: a selected home TV is unreachable by definition — no probe, no re-discovery, no
    // two-probe hold. A phone with no TV selected still reaches tv.status() → 'not_set'.
    const mobileData = await isOnMobileData();
    let next: HeaderTv;
    if (mobileData && tv.canWake()) {
      next = 'unreachable';
    } else {
      try {
        // Standby keeps the network up (Fast TV Start), so now-playing alone would look connected.
        if (isNative()) {
          next = await tv.status();
        } else {
          const health = await api.health();
          next = health.tv;
          this.serverWakeable = health.wakeable;
          this.serverWaking = health.waking;
          this.serverWakeError = health.wake_error ?? null;
        }
      } catch (e) {
        this.statusError = describe(e);
        this.tvNow = null;
        return;
      }
    }
    this.statusError = null;
    this.lastChecked = Date.now();
    // One failed probe (already re-tried once in withTv) must not flip a reachable TV to "unreachable";
    // confirm with a second consecutive failure. Mobile data is deterministic, so it skips the hold. After
    // an invalidate (null), the first answer commits at once — there is no reachable status to protect.
    if (!mobileData && next === 'unreachable' && this.tvStatus !== null && this.tvStatus !== 'unreachable') {
      if (!this.#confirmUnreachable) {
        this.#confirmUnreachable = true;
        return;
      }
    }
    this.#confirmUnreachable = false;
    this.tvStatus = next;
    if (this.tvDown) {
      this.tvNow = null;
    } else {
      try {
        this.tvNow = await tv.nowPlaying();
      } catch {
        this.tvNow = null; // the next poll re-checks the status
      }
    }
    this.now = Date.now();
    this.#writeProgress();
    if (isNative() && this.view.media) syncMediaControls(tv.currentIp());
  }

  async refreshSessions() {
    if (document.hidden) return;
    try {
      this.sessions = await api.currentSessions();
      this.sessionsError = null;
      if (isNative()) updateMediaControls(this.sessions.open);
    } catch (e) {
      this.sessionsError = describe(e); // keep the last known sessions
    }
  }

  #writeProgress() {
    const { matched, ad, open, tv: now } = this.view;
    if (!matched || ad || open === null || now === null) return;
    if (now.position_s === null) return;
    if (!progressDue(this.#mark, open.id, now.state, this.now)) return;
    this.#mark = { at: this.now, state: now.state, sessionId: open.id };
    api.progress(open.id, { position_s: now.position_s, duration_s: now.duration_s }).catch(() => {
      this.#mark = null; // best effort: the next poll retries
    });
  }
}

export const nowPlaying = new NowPlayingStore();
