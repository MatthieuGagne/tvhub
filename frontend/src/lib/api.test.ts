import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api, ApiError, setUnauthorizedHandler, describe as describeError } from './api';
import { connectivity } from './connectivity.svelte';
import { saveSettings } from './settings';

beforeEach(() => localStorage.clear());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('api layer', () => {
  it('prefixes base URL and sends bearer token', async () => {
    saveSettings({ baseUrl: 'https://x.run.app/', token: 'tok' });
    const fetchMock = vi.fn().mockResolvedValue(new Response('{"tv":"remote"}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api.health();
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://x.run.app/api/health');
    expect(new Headers(init.headers).get('authorization')).toBe('Bearer tok');
  });

  it('same-origin with no header when settings are empty', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await api.health();
    expect(fetchMock.mock.calls[0][0]).toBe('/api/health');
    expect(new Headers(fetchMock.mock.calls[0][1].headers).has('authorization')).toBe(false);
  });

  it('maps network failure to server_unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api.health()).rejects.toMatchObject({ code: 'server_unreachable', status: 0 });
  });

  it('describe returns an empty message for server_unreachable (offline banner owns it)', () => {
    const msg = describeError(new ApiError(0, 'server_unreachable', 'Unable to resolve host secret.example.com'));
    expect(msg).toBe('');
    expect(msg).not.toContain('secret.example.com');
  });

  it('connectivity flips offline on server_unreachable and clears on success', async () => {
    connectivity.offline = false;
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api.health()).rejects.toMatchObject({ code: 'server_unreachable' });
    expect(connectivity.offline).toBe(true);

    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"tv":"connected"}', { status: 200 })));
    await api.health();
    expect(connectivity.offline).toBe(false);
  });

  it('toutvTitles failure does not mark the app offline', async () => {
    connectivity.offline = false;
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api.toutvTitles('film')).rejects.toMatchObject({ code: 'server_unreachable' });
    expect(connectivity.offline).toBe(false);
  });

  it('toutvRefresh failure does not mark the app offline', async () => {
    connectivity.offline = false;
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    await expect(api.toutvRefresh()).rejects.toMatchObject({ code: 'server_unreachable' });
    expect(connectivity.offline).toBe(false);
  });

  it.each([502, 503, 504])('maps non-JSON %i gateway failure to server_unreachable', async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('Bad Gateway', { status, statusText: 'Bad Gateway' })));
    await expect(api.health()).rejects.toMatchObject({ code: 'server_unreachable', status: 0 });
  });

  it('keeps the backend error code from a JSON 503', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('{"error":"db_unreachable","detail":"x"}', { status: 503 })),
    );
    await expect(api.health()).rejects.toMatchObject({ code: 'db_unreachable', status: 503 });
  });

  it('calls the unauthorized handler on 401', async () => {
    const onUnauthorized = vi.fn();
    setUnauthorizedHandler(onUnauthorized);
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"error":"unauthorized"}', { status: 401 })));
    await expect(api.health()).rejects.toBeInstanceOf(ApiError);
    expect(onUnauthorized).toHaveBeenCalledOnce();
  });

  it('aborts the fetch when it times out', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn((_url: string, init: RequestInit) => new Promise<Response>((_, reject) => {
      init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    }));
    vi.stubGlobal('fetch', fetchMock);
    const p = api.progress(1, { position_s: 60, duration_s: 6000 });
    vi.advanceTimersByTime(15_000);
    await expect(p).rejects.toMatchObject({ code: 'server_unreachable', message: 'timed out' });
    expect((fetchMock.mock.calls[0][1] as RequestInit).signal?.aborted).toBe(true);
  });

  it('times out a response whose body stalls', async () => {
    vi.useFakeTimers();
    connectivity.offline = false;
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => {
      const body = new ReadableStream({
        start(c) {
          init.signal?.addEventListener('abort', () => c.error(new DOMException('aborted', 'AbortError')));
        },
      });
      return Promise.resolve(new Response(body, { status: 200 }));
    }));
    const rejected = expect(api.health()).rejects.toMatchObject({ code: 'server_unreachable', message: 'timed out' });
    await vi.advanceTimersByTimeAsync(15_000);
    await rejected;
    expect(connectivity.offline).toBe(true);
  });

  it('sends PUT for upsertDevice', async () => {
    saveSettings({ baseUrl: 'https://x.run.app', token: 'tok' });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response('{"mac":"aa:bb:cc:dd:ee:ff","name":"Salon","location":null,"model":null,"updated_at":"x"}', { status: 200 }),
    );
    vi.stubGlobal('fetch', fetchMock);
    await api.upsertDevice('aa:bb:cc:dd:ee:ff', { name: 'Salon' });
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe('https://x.run.app/api/devices/aa:bb:cc:dd:ee:ff');
    expect(init.method).toBe('PUT');
    expect(JSON.parse(init.body)).toEqual({ name: 'Salon' });
  });
});

describe('recommendationSeen', () => {
  const seenBody = { watched_date: '2026-12-29', rating: 4, liked: false, rewatch: false, tags: [] };

  it('returns the diary entry the seen answer logged', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(new Response('{"item":null,"diary_entry_id":5,"lb_sync_state":"synced"}')),
    );
    await expect(api.recommendationSeen(3, seenBody)).resolves.toEqual({
      diary_entry_id: 5,
      lb_sync_state: 'synced',
    });
  });

  it('fails when the server logged no diary entry', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{"item":null}')));
    await expect(api.recommendationSeen(3, seenBody)).rejects.toThrow();
  });
});
