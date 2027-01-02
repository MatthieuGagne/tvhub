import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, type FilmLogBody, type LogResult, type MyEntry } from './api';
import LogForm from './LogForm.svelte';

let destroy = () => {};
afterEach(() => {
  destroy();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

const entry = (over: Partial<MyEntry> = {}): MyEntry => ({
  id: 7,
  watched_date: '2026-12-29',
  rating: 4.5,
  liked: true,
  review_text: 'Great film',
  tags: 'a,b',
  ...over,
});

function mountForm(submit: (body: FilmLogBody, key: string) => Promise<LogResult>) {
  const component = mount(LogForm, {
    target: document.body,
    props: { title: 'Inland Empire', filmId: 5, defaultDate: '2027-01-01', submit, ondone: () => {}, onclose: () => {} },
  });
  destroy = () => unmount(component);
  flushSync();
}

function click(label: RegExp) {
  const b = [...document.body.querySelectorAll('button')].find((x) => label.test(x.textContent ?? ''));
  if (!b) throw new Error(`no button matching ${label}`);
  b.click();
  flushSync();
}

const form = () => document.body.querySelector<HTMLFormElement>('.log-form')!;

describe('LogForm idempotency key', () => {
  it('resends a failed log with the same key, and a new key once the log changes', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(null);
    const submit = vi
      .fn<(body: FilmLogBody, key: string) => Promise<LogResult>>()
      .mockRejectedValue(new ApiError(0, 'server_unreachable', 'timed out'));
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.querySelector('.log-form')).toBeTruthy());
    const saveButton = () => form().querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const save = () => form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    save();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(saveButton().disabled).toBe(false));
    save();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(saveButton().disabled).toBe(false));
    const review = form().querySelector('textarea')!;
    review.value = 'Better now';
    review.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    save();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(3));

    const keys = submit.mock.calls.map(([, key]) => key);
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
    expect(submit.mock.calls[2][0].review).toBe('Better now');
  });
});

describe('LogForm existing entry', () => {
  it('shows a loading state, then the choice for an already-logged film', async () => {
    let resolveEntry: (v: MyEntry) => void = () => {};
    vi.spyOn(api, 'filmEntry').mockReturnValue(new Promise((r) => (resolveEntry = r)));
    mountForm(async () => ({ diary_entry_id: 1, lb_sync_state: 'pending' }));
    expect(document.body.textContent).toContain('Loading');
    expect(document.body.querySelector('.log-form')).toBeNull();
    resolveEntry(entry());
    await vi.waitFor(() => expect(document.body.textContent).toContain('I watched it again'));
    expect(document.body.querySelector('.log-form')).toBeNull();
  });

  it('offers a retry instead of a blank form when the entry load fails', async () => {
    vi.spyOn(api, 'filmEntry').mockRejectedValue(new ApiError(502, 'tmdb_error', 'boom'));
    mountForm(async () => ({ diary_entry_id: 1, lb_sync_state: 'pending' }));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Retry'));
    expect(document.body.querySelector('.log-form')).toBeNull();
  });

  it('a first log opens blank', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(null);
    mountForm(async () => ({ diary_entry_id: 1, lb_sync_state: 'pending' }));
    await vi.waitFor(() => expect(document.body.querySelector('.log-form')).toBeTruthy());
    expect(document.body.textContent).not.toContain('I watched it again');
  });

  it('rewatch pre-fills and sends the choice, today and the untouched fields', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(entry());
    const submit = vi.fn<(body: FilmLogBody, key: string) => Promise<LogResult>>().mockResolvedValue({ diary_entry_id: 7, lb_sync_state: 'pending' });
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.textContent).toContain('I watched it again'));
    click(/I watched it again/i);
    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
    const body = submit.mock.calls[0][0];
    expect(body.entry_choice).toBe('rewatch');
    expect(body.entry_id).toBe(7);
    expect(body.watched_date).toBe('2027-01-01');
    expect(body.rating).toBe(4.5);
    expect(body.review).toBe('Great film');
    expect(body.liked).toBe(true);
    expect(body.base).toEqual({
      watched_date: '2026-12-29', rating: 4.5, review: 'Great film', liked: true, rewatch: false, tags: ['a', 'b'],
    });
  });

  it('edit keeps the existing date and sends the choice', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(entry());
    const submit = vi.fn<(body: FilmLogBody, key: string) => Promise<LogResult>>().mockResolvedValue({ diary_entry_id: 7, lb_sync_state: 'pending' });
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Edit my entry'));
    click(/Edit my entry/i);
    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
    const body = submit.mock.calls[0][0];
    expect(body.entry_choice).toBe('edit');
    expect(body.watched_date).toBe('2026-12-29');
    expect(body.review).toBe('Great film');
  });

  it('clearing the review on purpose sends null', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(entry());
    const submit = vi.fn<(body: FilmLogBody, key: string) => Promise<LogResult>>().mockResolvedValue({ diary_entry_id: 7, lb_sync_state: 'pending' });
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Edit my entry'));
    click(/Edit my entry/i);
    const textarea = form().querySelector('textarea')!;
    textarea.value = '';
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
    expect(submit.mock.calls[0][0].review).toBeNull();
  });

  it('a stale save shows a plain sentence, not the raw conflict', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValue(entry());
    const submit = vi
      .fn<(body: FilmLogBody, key: string) => Promise<LogResult>>()
      .mockRejectedValue(new ApiError(409, 'conflict', 'the diary entry changed; reload and try again'));
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Edit my entry'));
    click(/Edit my entry/i);
    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Reload'));
    expect(document.body.textContent).toContain('This entry changed since you opened it');
    expect(document.body.textContent).not.toContain('That action is not allowed');
  });

  it('a stale save keeps the user edits across a reload', async () => {
    vi.spyOn(api, 'filmEntry').mockResolvedValueOnce(entry()).mockResolvedValueOnce(entry({ rating: 2.0 }));
    const submit = vi
      .fn<(body: FilmLogBody, key: string) => Promise<LogResult>>()
      .mockRejectedValueOnce(new ApiError(409, 'conflict', 'the diary entry changed; reload and try again'))
      .mockResolvedValue({ diary_entry_id: 7, lb_sync_state: 'pending' });
    mountForm(submit);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Edit my entry'));
    click(/Edit my entry/i);
    const textarea = form().querySelector('textarea')!;
    textarea.value = 'My edited review';
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    flushSync();
    form().dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(document.body.textContent).toContain('Reload'));
    click(/Reload/i);
    await vi.waitFor(() => expect(document.body.textContent).toContain('Edit my entry'));
    click(/Edit my entry/i);
    await vi.waitFor(() => expect(document.body.querySelector('.log-form')).toBeTruthy());
    // The user's review edit is re-applied; the reloaded entry's rating (2.0) replaces the stale one.
    expect(form().querySelector('textarea')!.value).toBe('My edited review');
  });
});
