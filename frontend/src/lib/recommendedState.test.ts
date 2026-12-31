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
  vi.clearAllMocks();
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
    await Promise.resolve();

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

  it('submitMood posts the mood and waits for the build', async () => {
    waitUntilDoneMock.mockResolvedValue('done');
    apiMock.setMood.mockResolvedValue({ mood: { prompt: 'horror', once: false } });
    recommended.moodPrompt = 'horror';

    await recommended.submitMood();

    expect(apiMock.setMood).toHaveBeenCalledWith('horror', false);
    expect(waitUntilDoneMock).toHaveBeenCalledOnce();
    expect(recommended.moodOpen).toBe(false);
  });

  it('clearMood writes the returned recommendations to state and cache', async () => {
    const data = recs({ mood: null });
    apiMock.clearMood.mockResolvedValue(data);

    await recommended.clearMood();

    expect(recommended.data).toEqual(data);
    expect(recommendedCache.data).toEqual(data);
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
});

describe('recommended logging', () => {
  it('submitLog throws without a selected film', async () => {
    await expect(recommended.submitLog({} as never)).rejects.toThrow('no film selected');
  });

  it('submitLog posts the seen log for the selected film', async () => {
    recommended.logging = item;
    apiMock.recommendationSeen.mockResolvedValue({ status: 'ok' });

    await recommended.submitLog({} as never);

    expect(apiMock.recommendationSeen).toHaveBeenCalledWith(item.id, {});
  });
});

describe('recommended menu', () => {
  it('offers Maybe later only outside the maybe-later list', () => {
    const inList = recommended.menuFor(item, true).map((m) => m.label);
    const outList = recommended.menuFor(item, false).map((m) => m.label);
    expect(inList).not.toContain('Maybe later');
    expect(outList).toContain('Maybe later');
  });
});

describe('recommended leaving and coming back', () => {
  it('resumes waiting for a still-running build instead of getting stuck', async () => {
    apiMock.recommendations.mockResolvedValue(recs({ status: 'running', items: [] }));
    waitUntilDoneMock.mockReturnValue(new Promise(() => {})); // never settles: build still running

    const stop1 = recommended.start();
    await vi.waitFor(() => expect(waitUntilDoneMock).toHaveBeenCalledTimes(1));

    recommendedCache.data = null; // leaving the tab clears the cache
    stop1();
    expect(recommended.busy).toBe(false);

    const stop2 = recommended.start();
    await vi.waitFor(() => expect(waitUntilDoneMock).toHaveBeenCalledTimes(2));
    expect(recommended.data?.status).toBe('running');

    stop2();
  });
});
