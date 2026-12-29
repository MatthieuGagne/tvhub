import { describe, expect, it, vi } from 'vitest';

vi.mock('@capacitor/core', () => ({ registerPlugin: () => ({}) }));

import type { OpenSession } from './api';
import { cardSession } from './mediaControls';

const open: OpenSession = {
  id: 3,
  film_id: 7,
  service_id: 'tubi',
  plan: 'open',
  status: 'playing',
  started_at: '2026-12-24T19:00:00+00:00',
  last_position_s: 60,
  duration_s: 5400,
  launch_check: 'ok',
  diary_entry_id: null,
  manual: false,
  title: 'Heat',
  poster_url: 'https://image.tmdb.org/t/p/w342/heat.jpg',
  backdrop_url: 'https://image.tmdb.org/t/p/w780/heat-bg.jpg',
  year: 1995,
  runtime: 170,
  channel_id: '41468',
  library: { my_entry: null, playlists: ['Watchlist'] },
};

describe('cardSession', () => {
  it('sends the backdrop and the runtime in seconds', () => {
    expect(cardSession(open)).toEqual({
      title: 'Heat',
      year: 1995,
      artwork_url: 'https://image.tmdb.org/t/p/w780/heat-bg.jpg',
      channel_id: '41468',
      runtime_s: 10_200,
    });
  });

  it('falls back to the poster when TMDB has no backdrop', () => {
    expect(cardSession({ ...open, backdrop_url: null })?.artwork_url).toBe('https://image.tmdb.org/t/p/w342/heat.jpg');
  });

  it('has no artwork or runtime when the film has neither', () => {
    expect(cardSession({ ...open, backdrop_url: null, poster_url: null, runtime: null })).toMatchObject({
      artwork_url: null,
      runtime_s: null,
    });
  });

  it('is null when no session is open', () => {
    expect(cardSession(null)).toBeNull();
  });
});
