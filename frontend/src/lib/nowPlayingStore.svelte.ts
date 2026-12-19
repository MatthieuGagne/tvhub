import { api, describe, type CurrentSessions } from './api';
import { deriveNow, progressDue, type NowView, type ProgressMark, type TvNow } from './nowPlaying';
import { tv } from './tv';

const TV_POLL_MS = 2000;
const SESSIONS_POLL_MS = 10_000;

class NowPlayingStore {
  tvNow = $state<TvNow | null>(null);
  sessions = $state<CurrentSessions | null>(null);
  subscribed = $state<string[]>([]);
  tvDown = $state(false);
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

  async pollTv() {
    if (this.tvDown) {
      this.tvNow = null;
      return;
    }
    if (document.hidden) return;
    try {
      const np = await tv.nowPlaying();
      this.tvNow = { app: np.app, state: np.state, position_s: np.position_s, duration_s: np.duration_s };
    } catch {
      this.tvNow = null; // the header's TV status indicator reports why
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
    const { matched, open, tv: now } = this.view;
    if (!matched || open === null || now === null) return;
    if (!progressDue(this.#mark, open.id, now.state, this.now)) return;
    this.#mark = { at: this.now, state: now.state, sessionId: open.id };
    api.progress(open.id, { position_s: now.position_s, duration_s: now.duration_s }).catch(() => {
      this.#mark = null; // best effort: the next poll retries
    });
  }
}

export const nowPlaying = new NowPlayingStore();
