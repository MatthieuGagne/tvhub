import { flushSync, mount, unmount } from 'svelte';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError, type LogBody, type LogResult } from './api';
import LogForm from './LogForm.svelte';

let destroy = () => {};
afterEach(() => {
  destroy();
  document.body.innerHTML = '';
});

describe('LogForm idempotency key', () => {
  it('resends a failed log with the same key, and a new key once the log changes', async () => {
    const submit = vi
      .fn<(body: LogBody, key: string) => Promise<LogResult>>()
      .mockRejectedValue(new ApiError(0, 'server_unreachable', 'timed out'));
    const component = mount(LogForm, {
      target: document.body,
      props: { title: 'Inland Empire', defaultDate: '2026-12-29', submit, ondone: () => {}, onclose: () => {} },
    });
    destroy = () => unmount(component);
    flushSync();
    const form = document.body.querySelector<HTMLFormElement>('.log-form')!;
    const saveButton = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
    const save = () => form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    save();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(1));
    await vi.waitFor(() => expect(saveButton.disabled).toBe(false));
    save();
    await vi.waitFor(() => expect(submit).toHaveBeenCalledTimes(2));
    await vi.waitFor(() => expect(saveButton.disabled).toBe(false));
    const review = form.querySelector('textarea')!;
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
