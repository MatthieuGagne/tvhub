import { flushSync, mount, unmount } from 'svelte';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, type FilmDetail, type SearchHit } from './api';
import { filmOpenFromHit } from './filmOrigin';
import Lookup from './Lookup.svelte';
import { tv } from './tv';
import { emptyLookupSnapshot, lookup } from './lookupState.svelte';
import { nowPlaying } from './nowPlayingStore.svelte';

const isNativeMock = vi.hoisted(() => vi.fn<() => boolean>());
vi.mock('./platform', () => ({ isNative: isNativeMock }));
const openOnPhoneMock = vi.hoisted(() => vi.fn());
vi.mock('./openOnPhone', () => ({ openOnPhone: openOnPhoneMock }));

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
    justwatch_id: null,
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
  vi.spyOn(api, 'filmEntry').mockResolvedValue(null);
  isNativeMock.mockReturnValue(false);
});

afterEach(() => {
  destroy?.();
  destroy = null;
  lookup.restore(emptyLookupSnapshot());
  nowPlaying.tvStatus = null;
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
        my_entry: { id: 1, watched_date: '2026-12-22', rating: 4.5, liked: false, review_text: null, tags: null },
      });
    const logFilm = vi
      .spyOn(api, 'logFilm')
      .mockResolvedValue({ diary_entry_id: 1, lb_sync_state: 'pending' });

    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    const key = lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' });
    await lookup.refreshFilm(key);
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    button(document.body, /log \/ rate/i).click();
    flushSync();

    await vi.waitFor(() => expect(document.body.querySelector('.log-form')).not.toBeNull());
    const form = document.body.querySelector<HTMLFormElement>('.log-form');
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

    await vi.waitFor(() => expect(logFilm).toHaveBeenCalledWith(7, expect.objectContaining({ rating: 4.5 }), expect.any(String)));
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
      rentals: [{ service_id: 'cineplex', service_name: 'CosmoGo', kind: 'rent', price: 'CA$ 6.99', qualities: ['HD', '4K'], vf: true, tv: null }],
    });
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    expect(document.body.querySelector('.where')?.textContent).toContain('Netflix VF');
    expect(document.body.querySelector('.rentals')?.textContent).toBe('CosmoGo · Rent · CA$ 6.99 · HD/4K · VF');
  });

  it('opens the YouTube store video on the TV ahead of a store, which stays folded', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({
      ...baseDetail,
      youtube_rental: 'fVhKn6vmheQ',
      rentals: [{ service_id: 'amazon', service_name: 'Amazon Video', kind: 'rent', price: 'CA$ 5.99', qualities: [], vf: false,
        tv: { service_id: 'prime', service_name: 'Prime Video', content_id: 'amzn1.dv.gti.x' } }],
    });
    const launch = vi.spyOn(tv, 'youtubeLaunch').mockResolvedValue(undefined);
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    expect(() => button(document.body, / on Prime Video/)).toThrow();
    expect(document.body.querySelector('details .rentals')?.textContent).toBe('Amazon Video · Rent · CA$ 5.99');
    button(document.body, /Rent on YouTube/).click();
    expect(launch).toHaveBeenCalledWith('fVhKn6vmheQ');
  });
});

describe('Lookup single rent/buy action', () => {
  it('rents from the first (backend-ranked) store on the TV and folds the rest', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({
      ...baseDetail,
      rentals: [
        { service_id: 'amazon', service_name: 'Amazon Video', kind: 'rent', price: 'CA$ 5.99', qualities: ['HD'], vf: false,
          tv: { service_id: 'prime', service_name: 'Prime Video', content_id: 'amzn1.dv.gti.x' } },
        { service_id: 'itunes', service_name: 'Apple TV Store', kind: 'rent', price: 'CA$ 4.99', qualities: ['HD'], vf: false,
          tv: { service_id: 'appletv', service_name: 'Apple TV', content_id: null } },
      ],
    });
    const launch = vi.spyOn(tv, 'rentalLaunch').mockResolvedValue(undefined);
    const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    expect(() => button(document.body, /Apple TV/)).toThrow();
    button(document.body, /^Rent on Prime Video · CA\$ 5\.99$/).click();
    expect(launch).toHaveBeenCalledWith('prime', 'amzn1.dv.gti.x');
    expect(document.body.querySelector('details .rentals')?.textContent).toBe('Apple TV Store · Rent · CA$ 4.99 · HD');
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
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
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

describe('Lookup service chips', () => {
  it('shows chips from the results and filters by a service', async () => {
    const dune = { tmdb_id: 1, justwatch_id: 'jw1', title: 'Dune', year: 2021, poster_url: null, available: ['Netflix'] } as SearchHit;
    const arrival = { tmdb_id: 2, justwatch_id: 'jw2', title: 'Arrival', year: 2016, poster_url: null, available: ['Crave'] } as SearchHit;
    vi.spyOn(api, 'search').mockResolvedValue({ items: [dune, arrival], has_more: false, next: null, total: 2 });

    const component = mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();

    const input = document.body.querySelector<HTMLInputElement>('input')!;
    input.value = 'dune';
    input.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    document.body.querySelector<HTMLFormElement>('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    await vi.waitFor(() => expect(document.body.textContent).toContain('Dune'));
    const netflix = [...document.body.querySelectorAll('button')].find((b) => b.textContent === 'Netflix')!;
    expect(netflix).toBeDefined();
    netflix.click();
    flushSync();
    expect(document.body.textContent).toContain('Dune');
    expect(document.body.textContent).not.toContain('Arrival');
  });
});

describe('Lookup open on phone', () => {
  const primePlan = {
    service_id: 'prime', service_name: 'Prime Video', kind: 'deep_link' as const, channel_id: '13',
    content_id: 'gti', media_type: 'movie', post_launch_key: null, link_source: 'auto' as const,
    target_url: 'https://app.primevideo.com/detail?gti=x',
  };

  const hit = { tmdb_id: 329865, justwatch_id: 'tm123', title: 'Inland Empire', year: 2006, poster_url: null } as SearchHit;

  function mountFilm() {
    return mount(Lookup, {
      target: document.body,
      props: { onback: () => {}, onopenfilm: () => {}, onupdate: () => {}, ontvproblem: () => {}, switchSegment: () => {} },
    });
  }

  it('shows Open on phone and calls openOnPhone when unreachable on Android', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
    isNativeMock.mockReturnValue(true);
    openOnPhoneMock.mockResolvedValue(undefined);
    nowPlaying.tvStatus = 'unreachable';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    const open = button(document.body, /open on phone/i);
    open.click();
    expect(openOnPhoneMock).toHaveBeenCalledWith('https://app.primevideo.com/detail?gti=x');
  });

  it('shows Open on phone when the TV is in standby (screen off)', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
    isNativeMock.mockReturnValue(true);
    openOnPhoneMock.mockResolvedValue(undefined);
    nowPlaying.tvStatus = 'standby';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    const open = button(document.body, /open on phone/i);
    open.click();
    expect(openOnPhoneMock).toHaveBeenCalledWith('https://app.primevideo.com/detail?gti=x');
  });

  it('does not offer Open on phone while the status is unknown (null)', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = null; // first poll has not answered yet
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
  });

  it('does not offer Open on phone when no TV is selected (not_set)', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = 'not_set';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
  });

  it('keeps the TV button when the TV is connected, and when a plan has no URL', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({
      ...baseDetail,
      plans: [primePlan, { ...primePlan, service_id: 'appletv', service_name: 'Apple TV', target_url: null }],
    });
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = 'connected';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    expect([...document.body.querySelectorAll('button')].some((b) => /play on prime video/i.test(b.textContent ?? ''))).toBe(true);
    expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
  });

  it('never offers Open on phone in the browser, even when the status is unreachable', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({ ...baseDetail, plans: [primePlan] });
    isNativeMock.mockReturnValue(false); // the PC browser
    nowPlaying.tvStatus = 'unreachable';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    expect([...document.body.querySelectorAll('button')].some((b) => /play on prime video/i.test(b.textContent ?? ''))).toBe(true);
    expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
  });

  it('when unreachable, a plan without a target_url keeps the disabled TV button', async () => {
    vi.spyOn(api, 'playlists').mockResolvedValue([]);
    vi.spyOn(api, 'film').mockResolvedValue({
      ...baseDetail,
      plans: [{ ...primePlan, service_id: 'appletv', service_name: 'Apple TV', target_url: null }],
    });
    isNativeMock.mockReturnValue(true);
    nowPlaying.tvStatus = 'unreachable';
    await lookup.refreshFilm(lookup.openFilm(filmOpenFromHit(hit), { kind: 'results' }));
    const component = mountFilm();
    destroy = () => unmount(component);
    flushSync();

    // No "Open on phone" (no URL), and the TV button is shown but disabled (TV down).
    expect([...document.body.querySelectorAll('button')].some((b) => /open on phone/i.test(b.textContent ?? ''))).toBe(false);
    const tvButton = [...document.body.querySelectorAll('button')].find((b) => /play on apple tv/i.test(b.textContent ?? ''));
    expect(tvButton).toBeTruthy();
    expect(tvButton!.disabled).toBe(true);
  });
});
