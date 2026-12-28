import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, type FilmDetail, type SearchHit } from './api';
import { filmOpenFromHit } from './filmOrigin';
import Lookup from './Lookup.svelte';
import { tv } from './tv';
import { emptyLookupSnapshot, lookup } from './lookupState.svelte';

const baseDetail: FilmDetail = {
  film: {
    id: 7,
    letterboxd_slug: 'inland-empire',
    title: 'Inland Empire',
    year: 2006,
    poster_url: null,
    runtime: 180,
    director: 'David Lynch',
    tmdb_id: 329865,
  },
  plans: [],
  where_to_watch: [],
  rentals: [],
  youtube_rental: null,
  details: {
    overview: null,
    cast: [],
    trailer_key: null,
    french_title: null,
    genres: [],
    countries: [],
    imdb_score: null,
    imdb_votes: null,
    tmdb_score: null,
    jw_score: null,
  },
  my_entry: null,
};

let destroy: (() => void) | null = null;

beforeEach(() => {
  vi.spyOn(api, 'filmSimilar').mockResolvedValue({ seen: false, similar: [], loved: [] });
  vi.spyOn(api, 'filmSimilarByTmdb').mockResolvedValue({ seen: false, similar: [], loved: [] });
});

afterEach(() => {
  destroy?.();
  destroy = null;
  lookup.restore(emptyLookupSnapshot());
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

function button(container: Element, label: RegExp): HTMLButtonElement {
  const found = [...container.querySelectorAll('button')].find((b) => label.test(b.textContent ?? ''));
  if (!found) throw new Error(`No button matching ${label}`);
  return found as HTMLButtonElement;
}

describe('Lookup film detail rating', () => {
  it('rates the open film from the detail screen and refreshes My diary', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    const film = vi
      .spyOn(api, 'film')
      .mockResolvedValueOnce(baseDetail)
      .mockResolvedValueOnce({
        ...baseDetail,
        my_entry: { watched_date: '2026-12-22', rating: 4.5, liked: false, review_text: null },
      });
    const logFilm = vi
      .spyOn(api, 'logFilm')
      .mockResolvedValue({ diary_entry_id: 1, lb_sync_state: 'pending' });

    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    const key = lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' });
    await lookup.refreshFilm(key);
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    button(document.body, /log \/ rate/i).click();
    flushSync();

    const form = document.body.querySelector<HTMLFormElement>('.log-form');
    expect(form).not.toBeNull();
    const rating = form!.querySelector<HTMLSelectElement>('select')!;
    const option = rating.querySelector<HTMLOptionElement>('option[value="4.5"]')!;
    option.selected = true;
    // happy-dom does not match :checked on a selected <option>, which Svelte's select binding reads.
    const query = rating.querySelector.bind(rating);
    rating.querySelector = ((selector: string) => (selector === ':checked' ? option : query(selector))) as typeof rating.querySelector;
    rating.dispatchEvent(new Event('change', { bubbles: true }));
    flushSync();
    const save = button(form!, /save to diary/i);
    save.click();

    await vi.waitFor(() => expect(logFilm).toHaveBeenCalledWith(7, expect.objectContaining({ rating: 4.5 })));
    await vi.waitFor(() => expect(film).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(document.body.textContent).toContain('My diary'));
    expect(document.body.textContent).toContain('★ 4.5');
  });
});

describe('Lookup film detail rentals', () => {
  it('lists rent/buy offers only when none of your services can play the film', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({
      ...baseDetail,
      where_to_watch: [{ service_name: 'Netflix', subscribed: false, vf: true }],
      rentals: [{ service_id: 'itunes', service_name: 'Apple TV Store', kind: 'rent', price: 'CA$ 6.99', qualities: ['HD', '4K'], vf: true }],
    });
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    expect(document.body.querySelector('.where')?.textContent).toContain('Netflix VF');
    expect(document.body.querySelector('.rentals')?.textContent).toBe('Apple TV Store · Rent · CA$ 6.99 · HD/4K · VF');
  });

  it('opens the YouTube store video on the TV, even with no JustWatch rentals', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, youtube_rental: 'fVhKn6vmheQ' });
    const launch = vi.spyOn(tv, 'youtubeLaunch').mockResolvedValue(undefined);
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    expect(document.body.querySelector('.rentals')).toBeNull();
    button(document.body, /Rent on YouTube/).click();
    expect(launch).toHaveBeenCalledWith('fVhKn6vmheQ');
  });
});

describe('Lookup search pagination', () => {
  it('shows a "More results" button and appends the next page', async () => {
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    const hit2 = { tmdb_id: 42, justwatch_id: 'tm42', title: 'Night on Earth', year: 1991, poster_url: null } as SearchHit;
    const search = vi
      .spyOn(api, 'search')
      .mockResolvedValueOnce({ items: [hit], has_more: true, next: 'CURSOR_1', total: null })
      .mockResolvedValueOnce({ items: [hit2], has_more: false, next: null, total: null });

    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'night';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(document.body.textContent).toContain(hit.title));
    const more = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'More results')!;
    expect(more).toBeDefined();
    more.click();

    await vi.waitFor(() => expect(document.body.textContent).toContain(hit2.title));
    expect(search).toHaveBeenNthCalledWith(2, 'night', 'CURSOR_1');
    expect([...document.body.querySelectorAll('button')].some((b) => b.textContent === 'More results')).toBe(false);
  });
});
