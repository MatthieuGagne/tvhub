import { mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RecommendationItem, Recommendations } from './api';
import { recommendedCache } from './listCache.svelte';
import { recommended } from './recommendedState.svelte';
import Recommended from './Recommended.svelte';

vi.mock('./api', () => ({
  api: {
    recommendations: vi.fn(),
    recommendationsRefresh: vi.fn(),
    recommendationFeedback: vi.fn(),
    recommendationSeen: vi.fn(),
    recommendationReason: vi.fn(),
    setMood: vi.fn(),
    clearMood: vi.fn(),
  },
  describe: (e: unknown) => String(e),
}));
vi.mock('./waitUntilDone', () => ({ waitUntilDone: vi.fn() }));

import { api } from './api';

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

let destroy = () => {};
afterEach(() => {
  destroy();
  document.body.innerHTML = '';
  recommended.dispose();
  recommendedCache.data = null;
  recommended.data = null;
  recommended.now = Date.now();
});

describe('Recommended first render', () => {
  it('shows loading, not the stale list, when the cache was cleared while closed', () => {
    vi.mocked(api.recommendations).mockReturnValue(new Promise(() => {})); // hang the resume fetch
    recommended.data = recs({ status: 'ok', items: [item] }); // stale from the last mount
    recommendedCache.data = null; // cleared while the screen was closed

    const component = mount(Recommended, { target: document.body, props: { onopen: () => {} } });
    destroy = () => unmount(component);

    expect(document.body.textContent).toContain('Loading recommendations');
    expect(document.body.textContent).not.toContain('Arrival');
  });

  it('offers a Build button on a mouse instead of "pull down"', () => {
    stubHover(true);
    recommended.data = recs(); // empty, never built
    recommendedCache.data = recommended.data;
    const component = mount(Recommended, { target: document.body, props: { onopen: () => {} } });
    destroy = () => unmount(component);
    expect(document.querySelector('.ptr-button')?.textContent).toContain('Build a batch');
    expect(document.body.textContent).toContain('No recommendations yet.');
    expect(document.body.textContent).not.toContain('Pull down');
  });

  it('keeps the pull instruction on touch', () => {
    stubHover(false);
    recommended.data = recs();
    recommendedCache.data = recommended.data;
    const component = mount(Recommended, { target: document.body, props: { onopen: () => {} } });
    destroy = () => unmount(component);
    expect(document.querySelector('.ptr-button')).toBeNull();
    expect(document.body.textContent).toContain('Pull down to build a batch.');
  });

  it('shows the reason instead of inviting a retry when a build failed', () => {
    stubHover(true);
    recommended.data = recs({ items: [], status: 'failed', last_error: 'refill produced too few films' });
    recommendedCache.data = recommended.data;
    const component = mount(Recommended, { target: document.body, props: { onopen: () => {} } });
    destroy = () => unmount(component);
    expect(document.body.textContent).toContain('Recommendations are unavailable: refill produced too few films');
    expect(document.body.textContent).not.toContain('Pull down to build');
  });
});

function stubHover(hover: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: () => ({ matches: hover, addEventListener: () => {}, removeEventListener: () => {} }),
  });
}
