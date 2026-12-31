import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RecommendationItem, Recommendations } from './api';
import { recommendedCache } from './listCache.svelte';
import { recommended } from './recommendedState.svelte';

const apiMock = vi.hoisted(() => ({
  recommendations: vi.fn(),
  recommendationsRefresh: vi.fn(),
  recommendationFeedback: vi.fn(),
  recommendationSeen: vi.fn(),
  recommendationReason: vi.fn(),
  setMood: vi.fn(),
  clearMood: vi.fn(),
}));

vi.mock('./api', () => ({
  api: apiMock,
  describe: (e: unknown) => String(e),
}));

const waitUntilDoneMock = vi.hoisted(() => vi.fn());
vi.mock('./waitUntilDone', () => ({ waitUntilDone: waitUntilDoneMock }));

/** Flushes the microtask queue so fire-and-forget async work (like #resume) makes progress. */
async function flushAsync(times = 20) {
  for (let i = 0; i < times; i++) await Promise.resolve();
}

/** Points the mocked waitUntilDone at the real implementation, for tests that exercise polling. */
async function useRealPolling() {
  const actual = await vi.importActual<typeof import('./waitUntilDone')>('./waitUntilDone');
  waitUntilDoneMock.mockImplementation(actual.waitUntilDone as never);
}

function recs(over: Partial<Recommendations> = {}): Recommendations {
  return {
    status: 'ok',
    error: null,
    last_error: null,
    running_since: null,
    batch: null,
    items: [],
    maybe_later: [],
    queue_size: 0,
    mood: null,
    ...over,
  };
}

const item = { id: 1, title: 'Arrival', year: 2016, reason: '' } as RecommendationItem;

afterEach(() => {
  vi.resetAllMocks();
  recommended.dispose();
  recommendedCache.data = null;
  recommended.data = null;
  recommended.error = null;
  recommended.logging = null;
  recommended.panel = null;
  recommended.moodOpen = false;
  recommended.moodPrompt = '';
  recommended.moodOnce = false;
  recommended.moodExpanded = false;
  recommended.gaveUp = false;
});

describe('recommended.load', () => {
  it('fetches and writes both the state and the cache', async () => {
    const data = recs({ items: [item] });
    apiMock.recommendations.mockResolvedValue(data);

    await recommended.load();

    expect(recommended.data).toEqual(data);
    expect(recommendedCache.data).toEqual(data);
  });

  it('does not write state or cache when the screen disposed mid-flight', async () => {
    let resolveLoad!: (r: Recommendations) => void;
    apiMock.recommendations.mockReturnValue(new Promise((r) => (resolveLoad = r)));

    const stop = recommended.start();
    await vi.waitFor(() => expect(apiMock.recommendations).toHaveBeenCalled());
    stop(); // leave the tab while the request is in flight

    recommendedCache.data = null; // the tab switch already cleared it
    resolveLoad(recs({ items: [item] }));
    await flushAsync();

    expect(recommended.data).toBeNull();
    expect(recommendedCache.data).toBeNull();
  });
});

describe('recommended.refresh', () => {
  it('posts a refresh and waits for the build', async () => {
    waitUntilDoneMock.mockResolvedValue('done');
    apiMock.recommendationsRefresh.mockResolvedValue({ status: 'running', batch_id: 1 });

    await recommended.refresh();

    expect(apiMock.recommendationsRefresh).toHaveBeenCalledOnce();
    expect(waitUntilDoneMock).toHaveBeenCalledOnce();
    expect(recommended.busy).toBe(false);
  });

  it('sets gaveUp when polling gives up', async () => {
    waitUntilDoneMock.mockResolvedValue('gave_up');
    apiMock.recommendationsRefresh.mockResolvedValue({ status: 'running', batch_id: 1 });

    await recommended.refresh();

    expect(recommended.gaveUp).toBe(true);
  });

  it('a pull after giving up resumes waiting without starting another build', async () => {
    waitUntilDoneMock.mockResolvedValue('done');
    recommended.data = recs({ status: 'running', items: [] });
    recommended.gaveUp = true;

    await recommended.refresh();

    expect(apiMock.recommendationsRefresh).not.toHaveBeenCalled();
    expect(waitUntilDoneMock).toHaveBeenCalledOnce();
  });

  it('does not poll after leaving while the refresh POST is in flight', async () => {
    let resolveRefresh!: (value?: unknown) => void;
    apiMock.recommendationsRefresh.mockReturnValue(new Promise((r) => (resolveRefresh = r)));

    const p = recommended.refresh();
    await vi.waitFor(() => expect(apiMock.recommendationsRefresh).toHaveBeenCalled());
    recommended.dispose(); // leave mid-POST
    resolveRefresh();
    await p;

    expect(waitUntilDoneMock).not.toHaveBeenCalled();
    expect(apiMock.recommendations).not.toHaveBeenCalled();
  });

  it('does not write a late error after leaving mid-refresh', async () => {
    let rejectRefresh!: (e: Error) => void;
    apiMock.recommendationsRefresh.mockReturnValue(new Promise((_, rej) => (rejectRefresh = rej)));

    const p = recommended.refresh();
    await vi.waitFor(() => expect(apiMock.recommendationsRefresh).toHaveBeenCalled());
    recommended.dispose();
    rejectRefresh(new Error('boom'));
    await p;

    expect(recommended.error).toBeNull();
  });
});

describe('recommended feedback and mood', () => {
  it('mark(dismissed) posts feedback, reloads and asks why', async () => {
    apiMock.recommendationFeedback.mockResolvedValue({});
    apiMock.recommendations.mockResolvedValue(recs({}));

    await recommended.mark(item, 'dismissed');

    expect(apiMock.recommendationFeedback).toHaveBeenCalledWith(item.id, { status: 'dismissed' });
    expect(apiMock.recommendations).toHaveBeenCalled();
    expect(recommended.why?.item).toEqual(item);
  });

  it('mark(not_seen) posts feedback and reloads without asking why', async () => {
    apiMock.recommendationFeedback.mockResolvedValue({});
    apiMock.recommendations.mockResolvedValue(recs({}));

    await recommended.mark(item, 'not_seen');

    expect(apiMock.recommendationFeedback).toHaveBeenCalledWith(item.id, { status: 'not_seen' });
    expect(apiMock.recommendations).toHaveBeenCalled();
    expect(recommended.why).toBeNull();
  });

  it('mark does not reload or ask why after leaving mid-feedback', async () => {
    let resolveFeedback!: (value?: unknown) => void;
    apiMock.recommendationFeedback.mockReturnValue(new Promise((r) => (resolveFeedback = r)));
    apiMock.recommendations.mockResolvedValue(recs({}));

    const p = recommended.mark(item, 'dismissed');
    await vi.waitFor(() => expect(apiMock.recommendationFeedback).toHaveBeenCalled());
    recommended.dispose();
    resolveFeedback();
    await p;

    expect(apiMock.recommendations).not.toHaveBeenCalled();
    expect(recommended.why).toBeNull();
  });

  it('submitMood posts the mood and waits for the build', async () => {
    waitUntilDoneMock.mockResolvedValue('done');
    apiMock.setMood.mockResolvedValue({ mood: { prompt: 'horror', once: false } });
    recommended.moodPrompt = 'horror';

    await recommended.submitMood();

    expect(apiMock.setMood).toHaveBeenCalledWith('horror', false);
    expect(waitUntilDoneMock).toHaveBeenCalledOnce();
    expect(recommended.moodOpen).toBe(false);
  });

  it('submitMood does not poll after leaving mid-setMood', async () => {
    let resolveMood!: (value?: unknown) => void;
    apiMock.setMood.mockReturnValue(new Promise((r) => (resolveMood = r)));
    recommended.moodPrompt = 'horror';

    const p = recommended.submitMood();
    await vi.waitFor(() => expect(apiMock.setMood).toHaveBeenCalled());
    recommended.dispose();
    resolveMood();
    await p;

    expect(waitUntilDoneMock).not.toHaveBeenCalled();
  });

  it('clearMood writes the returned recommendations to state and cache', async () => {
    const data = recs({ mood: null });
    apiMock.clearMood.mockResolvedValue(data);

    await recommended.clearMood();

    expect(recommended.data).toEqual(data);
    expect(recommendedCache.data).toEqual(data);
  });

  it('clearMood does not write state or cache after leaving mid-call', async () => {
    let resolveClear!: (r: Recommendations) => void;
    apiMock.clearMood.mockReturnValue(new Promise((r) => (resolveClear = r)));

    const p = recommended.clearMood();
    await vi.waitFor(() => expect(apiMock.clearMood).toHaveBeenCalled());
    recommended.dispose();
    resolveClear(recs({ mood: null }));
    await p;

    expect(recommended.data).toBeNull();
    expect(recommendedCache.data).toBeNull();
  });

  it('giveReason posts the reason and clears why', async () => {
    apiMock.recommendationReason.mockResolvedValue({ item: null });
    apiMock.recommendations.mockResolvedValue(recs({}));
    recommended.askWhy(item);
    expect(recommended.why?.item).toEqual(item);

    await recommended.giveReason('known');

    expect(apiMock.recommendationReason).toHaveBeenCalledWith(item.id, 'known');
    expect(recommended.why).toBeNull();
  });

  it('the why prompt clears itself after 6 seconds', () => {
    vi.useFakeTimers();
    try {
      recommended.askWhy(item);
      expect(recommended.why?.item).toEqual(item);

      vi.advanceTimersByTime(6000);
      expect(recommended.why).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('recommended logging (passed as callbacks)', () => {
  it('submitLog keeps its receiver when detached', async () => {
    recommended.logging = item;
    apiMock.recommendationSeen.mockResolvedValue({ status: 'ok' });

    const { submitLog } = recommended;
    await submitLog({} as never);

    expect(apiMock.recommendationSeen).toHaveBeenCalledWith(item.id, {});
  });

  it('submitLog throws without a selected film', async () => {
    await expect(recommended.submitLog({} as never)).rejects.toThrow('no film selected');
  });

  it('logged clears the selection and reloads when detached', async () => {
    recommended.logging = item;
    apiMock.recommendations.mockResolvedValue(recs({}));

    const { logged } = recommended;
    await logged();

    expect(recommended.logging).toBeNull();
    expect(apiMock.recommendations).toHaveBeenCalled();
  });

  it('clearMood keeps its receiver when detached', async () => {
    const data = recs({ mood: null });
    apiMock.clearMood.mockResolvedValue(data);

    const { clearMood } = recommended;
    await clearMood();

    expect(recommended.data).toEqual(data);
    expect(recommendedCache.data).toEqual(data);
  });
});

describe('recommended menu', () => {
  it('offers Maybe later only outside the maybe-later list', () => {
    const inList = recommended.menuFor(item, true).map((m) => m.label);
    const outList = recommended.menuFor(item, false).map((m) => m.label);
    expect(inList).not.toContain('Maybe later');
    expect(outList).toContain('Maybe later');
  });

  it('the Add to playlist action opens the playlist panel', () => {
    const [add] = recommended.menuFor(item, false);
    expect(add.label).toBe('Add to playlist');

    add.action();

    expect(recommended.panel).toEqual({ itemId: item.id, kind: 'playlist' });
  });
});

describe('recommended screen lifecycle', () => {
  it('resets transient screen state when the tab is reopened', () => {
    recommended.error = 'boom';
    recommended.logging = item;
    recommended.panel = { itemId: 1, kind: 'playlist' };
    recommended.moodOpen = true;
    recommended.moodPrompt = 'horror';
    recommended.moodOnce = true;
    recommended.moodExpanded = true;
    recommended.gaveUp = true;

    recommendedCache.data = recs({ status: 'ok', items: [] }); // avoid a load on resume
    const stop = recommended.start();

    expect(recommended.error).toBeNull();
    expect(recommended.logging).toBeNull();
    expect(recommended.panel).toBeNull();
    expect(recommended.moodOpen).toBe(false);
    expect(recommended.moodPrompt).toBe('');
    expect(recommended.moodOnce).toBe(false);
    expect(recommended.moodExpanded).toBe(false);
    expect(recommended.gaveUp).toBe(false);

    stop();
  });

  it('starts from the cache value on mount, not stale state', () => {
    recommended.data = recs({ status: 'running', items: [] }); // stale state from before
    recommendedCache.data = null; // cleared by the tab switch
    apiMock.recommendations.mockResolvedValue(recs({ status: 'ok', items: [item] }));

    const stop = recommended.start();

    expect(recommended.data).toBeNull(); // loading, not the stale running data

    stop();
  });

  it('does not write a resume error after leaving mid-load', async () => {
    let rejectLoad!: (e: Error) => void;
    apiMock.recommendations.mockReturnValue(new Promise((_, rej) => (rejectLoad = rej)));

    const stop = recommended.start();
    await vi.waitFor(() => expect(apiMock.recommendations).toHaveBeenCalled());
    stop();
    rejectLoad(new Error('boom'));
    await flushAsync();

    expect(recommended.error).toBeNull();
  });

  it('refreshes the elapsed clock immediately when resuming a running build', () => {
    recommended.now = 0; // stale from before leaving
    recommendedCache.data = recs({ status: 'running', items: [], running_since: '2026-06-01T11:55:00Z' });
    apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [] }));

    const stop = recommended.start();

    expect(recommended.now).toBeGreaterThan(0); // updated for the first frame, not the stale 0

    stop();
  });
});

describe('recommended polling lifecycle (real waitUntilDone)', () => {
  it('leaving during an active poll makes no further api.recommendations calls', async () => {
    vi.useFakeTimers();
    try {
      await useRealPolling();
      apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [] }));

      const stop = recommended.start();
      await flushAsync();
      await vi.advanceTimersByTimeAsync(1500); // let the first poll complete

      stop(); // leave
      const callsAtLeave = apiMock.recommendations.mock.calls.length;
      expect(callsAtLeave).toBeGreaterThanOrEqual(1);

      await vi.advanceTimersByTimeAsync(1500 * 3);
      expect(apiMock.recommendations.mock.calls.length).toBe(callsAtLeave);
    } finally {
      vi.useRealTimers();
    }
  });

  it('leaving during a refresh and returning leaves exactly one polling loop', async () => {
    vi.useFakeTimers();
    try {
      await useRealPolling();
      let resolveRefresh!: (value?: unknown) => void;
      apiMock.recommendationsRefresh.mockReturnValue(new Promise((r) => (resolveRefresh = r)));
      apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [] }));

      const refreshPromise = recommended.refresh();
      await flushAsync();
      expect(apiMock.recommendationsRefresh).toHaveBeenCalled();

      // leave while the refresh POST is in flight
      recommended.dispose();
      resolveRefresh();
      await refreshPromise;

      // come back
      recommendedCache.data = null;
      const stop = recommended.start();
      await flushAsync();
      const callsAfterReturn = apiMock.recommendations.mock.calls.length;

      // one interval → exactly one poll (one loop), not two
      await vi.advanceTimersByTimeAsync(1500);
      expect(apiMock.recommendations.mock.calls.length).toBe(callsAfterReturn + 1);

      stop();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('recommended stale cache on leave', () => {
  it('leaving during the refresh POST drops the cache so return picks up the build', async () => {
    vi.useFakeTimers();
    try {
      await useRealPolling();
      let resolveRefresh!: (value?: unknown) => void;
      apiMock.recommendationsRefresh.mockReturnValue(new Promise((r) => (resolveRefresh = r)));
      recommendedCache.data = recs({ status: 'ok', items: [item] }); // an old completed list

      const refreshPromise = recommended.refresh();
      await flushAsync();
      expect(apiMock.recommendationsRefresh).toHaveBeenCalled();

      recommended.dispose(); // leave mid-POST
      expect(recommendedCache.data).toBeNull(); // stale list dropped

      resolveRefresh();
      await refreshPromise;

      // return: fetch fresh, then poll the running build (exactly one loop)
      apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [item] }));
      const stop = recommended.start();
      await flushAsync();
      const callsAfterReturn = apiMock.recommendations.mock.calls.length;
      expect(callsAfterReturn).toBeGreaterThanOrEqual(1);

      await vi.advanceTimersByTimeAsync(1500);
      expect(apiMock.recommendations.mock.calls.length).toBe(callsAfterReturn + 1);

      stop();
    } finally {
      vi.useRealTimers();
    }
  });

  it('leaving during mark(dismissed) drops the cache so return refetches', async () => {
    let resolveFeedback!: (value?: unknown) => void;
    apiMock.recommendationFeedback.mockReturnValue(new Promise((r) => (resolveFeedback = r)));
    recommendedCache.data = recs({ status: 'ok', items: [item] });

    const p = recommended.mark(item, 'dismissed');
    await vi.waitFor(() => expect(apiMock.recommendationFeedback).toHaveBeenCalled());
    recommended.dispose();
    resolveFeedback();
    await p;

    expect(recommendedCache.data).toBeNull();
  });

  it('leaving with nothing pending keeps the cache, so return does not fetch', async () => {
    recommendedCache.data = recs({ status: 'ok', items: [item] });

    const stop = recommended.start();
    await flushAsync();
    expect(apiMock.recommendations).not.toHaveBeenCalled();

    stop();
    expect(recommendedCache.data).not.toBeNull();

    const stop2 = recommended.start();
    await flushAsync();
    expect(apiMock.recommendations).not.toHaveBeenCalled();
    stop2();
  });

  it('leaving mid-poll and returning keeps the previous list while polling resumes', async () => {
    vi.useFakeTimers();
    try {
      await useRealPolling();
      apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [item] }));

      const stop1 = recommended.start();
      await flushAsync();
      expect(recommendedCache.data?.status).toBe('running');
      expect(recommendedCache.data?.items).toHaveLength(1);

      stop1(); // leave mid-poll: the cache already says running, so keep it
      expect(recommendedCache.data).not.toBeNull();

      const stop2 = recommended.start();
      await flushAsync();
      expect(recommended.data?.items).toHaveLength(1);
      expect(recommended.data?.status).toBe('running');

      stop2();
    } finally {
      vi.useRealTimers();
    }
  });
});
