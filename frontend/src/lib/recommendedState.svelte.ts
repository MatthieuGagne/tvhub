import {
  api,
  describe,
  type LogBody,
  type LogResult,
  type NotInterestedReason,
  type RecommendationItem,
  type Recommendations,
} from './api';
import type { MenuItem, PanelKind } from './filmCard';
import { recommendedCache } from './listCache.svelte';
import { elapsedLabel } from './elapsed';
import { waitUntilDone } from './waitUntilDone';

const WHY_MS = 6000;
export const REASONS: [NotInterestedReason, string][] = [
  ['known', 'Already know it'],
  ['mood', 'Not in the mood'],
  ['weak', 'Looks weak'],
];

/**
 * Headless controller for the Recommended screen: polling with cancellation, mood lifecycle,
 * timers, feedback and cache updates. The component renders; this holds the rules.
 */
class RecommendedStore {
  data = $state<Recommendations | null>(recommendedCache.data);
  error = $state<string | null>(null);
  busy = $state(false);
  logging = $state<RecommendationItem | null>(null);
  panel = $state<{ itemId: number; kind: PanelKind } | null>(null);
  refreshStartedAt = $state<number | null>(null);
  now = $state(Date.now());
  moodOpen = $state(false);
  moodPrompt = $state('');
  moodOnce = $state(false);
  moodExpanded = $state(false);
  gaveUp = $state(false);
  why = $state<{ item: RecommendationItem } | null>(null);

  mood = $derived(this.data?.mood ?? null);
  moodBusy = $derived(this.mood?.status === 'parsing' || this.mood?.status === 'filling');
  building = $derived(this.busy || this.data?.status === 'running');
  startedAt = $derived.by(() => {
    if (this.data?.status === 'running' && this.data.running_since) {
      const parsed = Date.parse(this.data.running_since);
      if (Number.isFinite(parsed)) return parsed;
    }
    return this.building ? this.refreshStartedAt : null;
  });
  elapsed = $derived(this.startedAt === null ? '' : elapsedLabel(this.startedAt, this.now));
  rebuilding = $derived(this.building && (this.data?.items.length ?? 0) > 0);

  #users = 0;
  /** Bumped on dispose so in-flight work knows the screen went away. */
  #gen = 0;
  #nowTimer: ReturnType<typeof setInterval> | undefined;
  #whyTimer: ReturnType<typeof setTimeout> | undefined;

  /** Mount one component; returns the cleanup for `onMount`. */
  start(): () => void {
    if (this.#users++ === 0) void this.#resume();
    return () => {
      if (--this.#users > 0) return;
      this.dispose();
    };
  }

  /** Stops polling and in-flight work; the screen went away. Leaving must not write the cache or keep polling. */
  dispose() {
    this.#gen++;
    this.busy = false;
    this.refreshStartedAt = null;
    this.#stopNow();
    this.#clearWhy();
  }

  async #resume() {
    try {
      if (recommendedCache.data === null) await this.load();
      if (this.data?.status === 'running') await this.waitForBuild();
    } catch (e) {
      this.error = describe(e);
    }
  }

  async load() {
    const gen = this.#gen;
    const data = await api.recommendations();
    if (gen !== this.#gen) return data; // disposed meanwhile: leave state and cache alone
    this.data = data;
    recommendedCache.data = data;
    if (data.status === 'running') {
      if (this.refreshStartedAt === null) this.refreshStartedAt = Date.now();
      this.now = Date.now();
    } else {
      this.refreshStartedAt = null;
    }
    this.#syncNow();
    return data;
  }

  async waitForBuild() {
    this.gaveUp = false;
    const gen = this.#gen;
    const outcome = await waitUntilDone(() => this.load(), undefined, () => gen !== this.#gen);
    if (gen === this.#gen && outcome === 'gave_up') this.gaveUp = true;
  }

  async refresh() {
    if (this.building) {
      // After giving up, a pull resumes waiting for the running build instead of starting another.
      if (this.gaveUp) await this.waitForBuild().catch((e) => (this.error = describe(e)));
      return;
    }
    this.error = null;
    this.busy = true;
    this.refreshStartedAt = Date.now();
    this.now = this.refreshStartedAt;
    this.#syncNow();
    const gen = this.#gen;
    try {
      await api.recommendationsRefresh();
      await this.waitForBuild();
    } catch (e) {
      if (gen === this.#gen) this.error = describe(e);
    } finally {
      if (gen === this.#gen) {
        this.busy = false;
        if (this.data?.status !== 'running') this.refreshStartedAt = null;
        this.#syncNow();
      }
    }
  }

  async mark(item: RecommendationItem, status: 'not_seen' | 'dismissed') {
    this.error = null;
    try {
      await api.recommendationFeedback(item.id, { status });
      await this.load();
      if (status === 'dismissed') this.askWhy(item);
    } catch (e) {
      this.error = describe(e);
    }
  }

  async submitLog(body: LogBody): Promise<LogResult> {
    if (!this.logging) throw new Error('no film selected');
    return api.recommendationSeen(this.logging.id, body);
  }

  async logged() {
    this.logging = null;
    try {
      await this.load();
    } catch (e) {
      this.error = describe(e);
    }
  }

  async submitMood() {
    const prompt = this.moodPrompt.trim();
    if (!prompt || this.building) return;
    this.error = null;
    try {
      await api.setMood(prompt, this.moodOnce);
      this.moodOpen = false;
      this.moodPrompt = '';
      this.moodExpanded = false;
      await this.waitForBuild();
    } catch (e) {
      this.error = describe(e);
    }
  }

  async clearMood() {
    this.error = null;
    try {
      const r = await api.clearMood();
      this.moodExpanded = false;
      this.data = r;
      recommendedCache.data = r;
      this.#syncNow();
    } catch (e) {
      this.error = describe(e);
    }
  }

  askWhy(item: RecommendationItem) {
    clearTimeout(this.#whyTimer);
    this.why = { item };
    this.#whyTimer = setTimeout(() => (this.why = null), WHY_MS);
  }

  async giveReason(reason: NotInterestedReason) {
    if (!this.why) return;
    const item = this.why.item;
    this.#clearWhy();
    this.error = null;
    try {
      await api.recommendationReason(item.id, reason);
      await this.load();
    } catch (e) {
      this.error = describe(e);
    }
  }

  menuFor(item: RecommendationItem, inMaybeLater: boolean): MenuItem[] {
    const items: MenuItem[] = [{ label: 'Add to playlist', action: () => (this.panel = { itemId: item.id, kind: 'playlist' }) }];
    if (!inMaybeLater) items.push({ label: 'Maybe later', action: () => this.mark(item, 'not_seen') });
    items.push({ label: 'Not interested', action: () => this.mark(item, 'dismissed') });
    return items;
  }

  /** Runs the once-a-second `now` ticker only while a build is in progress. */
  #syncNow() {
    if (this.building && this.#nowTimer === undefined) {
      this.now = Date.now();
      this.#nowTimer = setInterval(() => (this.now = Date.now()), 1000);
    } else if (!this.building && this.#nowTimer !== undefined) {
      this.#stopNow();
    }
  }

  #stopNow() {
    clearInterval(this.#nowTimer);
    this.#nowTimer = undefined;
  }

  #clearWhy() {
    clearTimeout(this.#whyTimer);
    this.#whyTimer = undefined;
    this.why = null;
  }
}

export const recommended = new RecommendedStore();
