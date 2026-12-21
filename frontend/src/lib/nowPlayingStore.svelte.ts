import { api, describe, type CurrentSessions, type TvState } from './api';
import { deriveNow, progressDue, type NowView, type ProgressMark, type TvNow } from './nowPlaying';
import { isNative } from './platform';
import { tv, type TvStatus } from './tv';

/** The phone talks to the TV itself; the browser asks the backend, which may only reach it remotely. */
export type HeaderTv = TvState | TvStatus;

const TV_POLL_MS = 2000;
const SESSIONS_POLL_MS = 10_000;

class NowPlayingStore {
  tvNow = $state<TvNow | null>(null);
  sessions = $state<CurrentSessions | null>(null);
  subscribed = $state<string[]>([]);
  /** null until the first check answers. */
  tvStatus = $state<HeaderTv | null>(null);
  /** The status check itself failed (backend unreachable, bad token). */
  statusError = $state<string | null>(null);
  /** Timestamp of the last successful status check, for the "Unknown, last checked …" label while offline. */
  lastChecked = $state<number | null>(null);
  /** The phone talks to the TV directly; the browser asks the backend. Either way a TV that can't be
   *  controlled is down — the browser only ever reports the backend states, never standby/not_set. */
  tvDown = $derived(
    this.tvStatus !== null &&
    (isNative()
      ? this.tvStatus !== 'connected'
      : this.tvStatus === 'unreachable' || this.tvStatus === 'control_disabled' || this.tvStatus === 'remote'),
  );
  sessionsError = $state<string | null>(null);
  now = $state(Date.now());
  view: NowView = $derived(deriveNow(this.tvNow, this.sessions, this.subscribed, this.now));

  #users = 0;
  #timers: ReturnType<typeof setInterval>[] = [];
  #mark: ProgressMark | null = null;

  /** Start polling while at least one component is mounted; returns the cleanup for `onMount`. */
  start(): () => void {
    if (this.#users++ === 0) {
      void this.#loadSubscribed();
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

  #onVisible = () => {
    if (document.hidden) return;
    void this.pollTv();
    void this.refreshSessions();
  };

  async #loadSubscribed() {
    try {
      this.subscribed = (await api.remoteContext()).subscribed_channels;
    } catch {
      // Without it "What's this?" stays hidden; the next start() retries.
    }
  }

  /** One check feeds every screen: the header, the strip and Now Playing read the same status. */
  async pollTv() {
    if (document.hidden) return;
    try {
      // Standby keeps the network up (Fast TV Start), so now-playing alone would look connected.
      this.tvStatus = isNative() ? await tv.status() : (await api.health()).tv;
      this.statusError = null;
      this.lastChecked = Date.now();
    } catch (e) {
      this.statusError = describe(e);
      this.tvNow = null;
      return;
    }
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
  }

  async refreshSessions() {
    if (document.hidden) return;
    try {
      this.sessions = await api.currentSessions();
      this.sessionsError = null;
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
