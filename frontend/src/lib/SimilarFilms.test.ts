import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, type FilmSimilar } from './api';
import SimilarFilms from './SimilarFilms.svelte';

let destroy: (() => void) | null = null;

afterEach(() => {
  destroy?.();
  destroy = null;
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

const unseen: FilmSimilar = {
  seen: false,
  similar: [
    {
      film_id: 11,
      tmdb_id: 101,
      title: 'Alpha',
      year: 2000,
      poster_url: null,
      available: ['Tubi'],
    },
  ],
  loved: [
    {
      film_id: 4,
      tmdb_id: 103,
      title: 'Loved',
      year: 1990,
      poster_url: null,
      rating: 4.5,
    },
  ],
};

function render(props: { filmId: number | null; tmdbId: number | null; onopen: (open: unknown) => void }) {
  const component = mount(SimilarFilms, { target: document.body, props });
  destroy = () => unmount(component);
  flushSync();
}

describe('SimilarFilms', () => {
  it('shows both blocks for an unseen film and opens a tapped neighbour', async () => {
    vi.spyOn(api, 'filmSimilar').mockResolvedValue(unseen);
    const onopen = vi.fn();
    render({ filmId: 7, tmdbId: 500, onopen });
    expect(document.body.textContent).not.toContain('If you like this');
    expect(document.body.textContent).toContain('Finding similar films…');

    await vi.waitFor(() => expect(document.body.textContent).toContain('If you like this, you could also watch…'));
    expect(document.body.textContent).not.toContain('Finding similar films…');
    expect(document.body.textContent).toContain("You'd like this because you loved…");
    expect(document.body.textContent).toContain('Alpha');
    expect(document.body.textContent).toContain('Loved');
    expect(document.body.textContent).toContain('★ 4.5');
    expect(document.body.textContent).toContain('Tubi');

    const alpha = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.includes('Alpha'))!;
    alpha.click();
    expect(onopen).toHaveBeenCalledWith(
      expect.objectContaining({ filmId: 11, tmdbId: 101, title: 'Alpha', year: 2000 }),
    );

    const loved = [...document.body.querySelectorAll('button')].find((b) => b.textContent?.includes('Loved'))!;
    loved.click();
    expect(onopen).toHaveBeenLastCalledWith(
      expect.objectContaining({ filmId: 4, tmdbId: 103, title: 'Loved' }),
    );
  });

  it('uses the past-tense heading and hides the loved block for a seen film', async () => {
    vi.spyOn(api, 'filmSimilar').mockResolvedValue({ ...unseen, seen: true });
    render({ filmId: 7, tmdbId: 500, onopen: () => {} });

    await vi.waitFor(() => expect(document.body.textContent).toContain('If you liked this, you could also watch…'));
    expect(document.body.textContent).not.toContain('If you like this, you could also watch…');
    expect(document.body.textContent).not.toContain("You'd like this because you loved…");
    expect(document.body.textContent).not.toContain('Loved');
  });

  it('hides both blocks when the response has no films', async () => {
    vi.spyOn(api, 'filmSimilar').mockResolvedValue({ seen: false, similar: [], loved: [] });
    render({ filmId: 7, tmdbId: 500, onopen: () => {} });

    await vi.waitFor(() => expect(api.filmSimilar).toHaveBeenCalledWith(7));
    flushSync();
    expect(document.body.textContent).not.toContain('watch…');
    expect(document.body.textContent).not.toContain('loved…');
  });

  it('loads by TMDB id when no film id is known', async () => {
    const byTmdb = vi.spyOn(api, 'filmSimilarByTmdb').mockResolvedValue(unseen);
    render({ filmId: null, tmdbId: 500, onopen: () => {} });

    await vi.waitFor(() => expect(byTmdb).toHaveBeenCalledWith(500));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Alpha'));
  });
});
