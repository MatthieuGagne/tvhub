import { connectivity } from './connectivity.svelte';
import { loadSettings } from './settings';
import { RokuControlDisabled, RokuUnreachable } from './roku';

import type { components } from './api.gen';

type S = components['schemas'];
export type Plan = S['Plan'];
export type PlanKind = Plan['kind'];
export type Film = S['Film'];
export type FilmDetails = S['FilmDetails'];
export type MyEntry = S['MyEntry'];
export type RemoteApp = S['RemoteApp'];
export type NowPlaying = S['NowPlaying'];
export type WatchOption = S['WatchOption'];
export type RentalOffer = S['RentalOffer'];
export type RentalApp = S['RentalApp'];
export type FilmDetail = S['FilmDetail'];
export type SearchHit = S['SearchHit'];
export type Page<T> = Omit<S['SearchPage'], 'items'> & { items: T[] };
export type PlaylistEntry = S['PlaylistEntry'];
export type SearchResult = S['SearchPage'];
export type Session = S['Session'];
/** What the library knows about the open session's film. */
export type SessionLibrary = S['SessionLibrary'];
export type OpenSession = S['OpenSession'];
export type CurrentSessions = S['CurrentSessions'];
export type Health = S['Health'];
export type TvState = S['Health']['tv'];
export type WakeStarted = S['WakeStarted'];
export type PostLaunch = S['PostLaunch'];
export type EcpAction = S['EcpAction'];
export type LaunchResult = S['LaunchResult'];
export type RemoteContext = S['RemoteContext'];
export type LogBody = S['LogBody'];
export type FilmLogBody = S['FilmLogBody'];
/** 'dirty': a rewatch overwrote an entry already on Letterboxd. */
export type LogResult = S['LogResult'];
export type LetterboxdStatus = S['LetterboxdStatus'];
export type LetterboxdSyncResult = S['SyncReport'];
export type DeviceRecord = S['DeviceRecord'];
export type ServiceInfo = S['ServiceInfo'];
export type ServiceSave = S['ServiceItem'];
export type PlaylistSummary = S['PlaylistSummary'];
export type PlaylistDetail = S['PlaylistDetail'];
export type OfferRefresh = S['OfferRefresh'];
export type PlaylistSort = 'position' | 'title' | 'year' | 'added';
export type PlaylistView = { query: string; sort: PlaylistSort };
export type TouTvTitle = S['TouTvTitle'];
export type TouTvKind = TouTvTitle['kind'];
export type YouTubeVideo = S['YouTubeVideo'];
export type DiaryEntry = S['DiaryEntry'];
export type RecommendationItem = S['RecommendationItem'];
export type RecommendationSource = RecommendationItem['source'];
export type RecommendationSlot = NonNullable<RecommendationItem['slot']>;
export type RecommendationStats = S['RecommendationStats'];
export type RecommendationBatch = S['RecommendationBatch'];
export type MoodState = S['MoodState'];
export type Recommendations = S['Recommendations'];
export type SimilarFilm = S['SimilarFilm'];
export type LovedFilm = S['LovedFilm'];
export type FilmSimilar = S['FilmSimilar'];
export type NotInterestedReason = S['ReasonBody']['reason'];
export type RecommendationFeedbackBody = {
  status: 'seen' | 'not_seen' | 'dismissed';
  watched_date?: string;
  rating?: number | null;
  review?: string | null;
  liked?: boolean;
  rewatch?: boolean;
  tags?: string[];
  entry_choice?: 'edit' | 'rewatch' | null;
  entry_id?: number | null;
  base?: LogBody | null;
};

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
  ) {
    super(message);
  }
}

async function parse<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const hasError = typeof data?.error === 'string' && data.error !== '';
    if ((res.status === 502 || res.status === 503 || res.status === 504) && !hasError) {
      throw new ApiError(0, 'server_unreachable', `HTTP ${res.status} ${res.statusText}`.trim());
    }
    const detail = typeof data?.detail === 'string' ? data.detail : JSON.stringify(data?.detail ?? res.statusText);
    throw new ApiError(res.status, data?.error ?? `http_${res.status}`, detail);
  }
  return data as T;
}

const TIMEOUT_MS = 15_000;
const timedOut = () => new ApiError(0, 'server_unreachable', 'timed out');
let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export function apiUrl(path: string): string {
  return loadSettings().baseUrl + path;
}

async function request<T>(
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body?: BodyInit,
  contentType?: string,
  extraHeaders?: Record<string, string>,
  markOffline = true,
): Promise<T> {
  const { token } = loadSettings();
  const headers: Record<string, string> = { ...extraHeaders };
  if (contentType) headers['content-type'] = contentType;
  if (token) headers['authorization'] = `Bearer ${token}`;
  // The timeout covers the whole exchange, body included, and aborts the fetch so a timed-out
  // request is not left running behind the UI's back.
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  try {
    const res = await fetch(apiUrl(path), { method, headers, body, signal: controller.signal });
    if (res.status === 401) onUnauthorized();
    const data = await parse<T>(res);
    // parse() swallows a body-read failure, so an abort mid-body surfaces here.
    if (controller.signal.aborted) throw timedOut();
    connectivity.offline = false;
    return data;
  } catch (e) {
    if (controller.signal.aborted) {
      if (markOffline) connectivity.offline = true;
      throw timedOut();
    }
    if (e instanceof ApiError) {
      if (markOffline && e.code === 'server_unreachable') connectivity.offline = true;
      throw e;
    }
    if (markOffline) connectivity.offline = true;
    throw new ApiError(0, 'server_unreachable', String(e));
  } finally {
    clearTimeout(timer);
  }
}

const call = <T>(
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
  headers?: Record<string, string>,
  opts?: { markOffline?: boolean },
) =>
  request<T>(
    method,
    path,
    body === undefined ? undefined : JSON.stringify(body),
    body === undefined ? undefined : 'application/json',
    headers,
    opts?.markOffline ?? true,
  );

export const api = {
  health: () => call<Health>('GET', '/api/health'),
  film: (ref: string, hint?: { title: string; year: number | null; justwatch_id?: string }) => {
    const q = new URLSearchParams({ ref });
    if (hint) {
      q.set('title', hint.title);
      if (hint.year != null) q.set('year', String(hint.year));
      if (hint.justwatch_id) q.set('justwatch_id', hint.justwatch_id);
    }
    return call<FilmDetail>('GET', `/api/films?${q}`);
  },
  filmById: (id: number) => call<FilmDetail>('GET', `/api/films/${id}`),
  filmEntry: (id: number) => call<MyEntry | null>('GET', `/api/films/${id}/entry`),
  filmSimilar: (id: number) => call<FilmSimilar>('GET', `/api/films/${id}/similar`),
  search: (q: string, cursor?: string | null) => {
    const p = new URLSearchParams({ q });
    if (cursor) p.set('cursor', cursor);
    return call<SearchResult>('GET', `/api/search?${p}`);
  },
  play: (filmId: number, plan: Plan) =>
    call<LaunchResult>('POST', `/api/films/${filmId}/play`, {
      service_id: plan.service_id,
      kind: plan.kind,
    }),
  session: (id: number) => call<Session>('GET', `/api/sessions/${id}`),
  currentSessions: () => call<CurrentSessions>('GET', '/api/sessions/current'),
  attach: (filmId: number, channelId: string) =>
    call<Session>('POST', '/api/sessions/attach', { film_id: filmId, channel_id: channelId }),
  progress: (id: number, body: { position_s: number | null; duration_s: number | null }) =>
    call<Session>('POST', `/api/sessions/${id}/progress`, body),
  /** `key` is kept across retries of one log, so the backend logs it once (#285). */
  logFilm: (filmId: number, body: FilmLogBody, key: string) =>
    call<LogResult>('POST', `/api/films/${filmId}/log`, body, { 'idempotency-key': key }),
  close: (id: number, status: 'unfinished' | 'not_watched') =>
    call<Session>('POST', `/api/sessions/${id}/close`, { status }),
  launchCheck: (
    id: number,
    body: { ok: boolean; position_s: number | null; duration_s: number | null; link_source: string | null },
  ) => call<Session>('POST', `/api/sessions/${id}/launch-check`, body),
  refreshOffers: () => call<OfferRefresh>('POST', '/api/offers/refresh'),
  playlists: () => call<PlaylistSummary[]>('GET', '/api/playlists'),
  playlist: (id: number, cursor?: string | null, view?: PlaylistView) => {
    const p = new URLSearchParams();
    if (cursor) p.set('offset', cursor);
    const q = view?.query.trim();
    if (q) p.set('q', q);
    if (view && view.sort !== 'position') p.set('sort', view.sort);
    const qs = p.toString();
    return call<PlaylistDetail>('GET', `/api/playlists/${id}${qs ? `?${qs}` : ''}`);
  },
  addToPlaylist: (playlistId: number, filmId: number) =>
    call<{ added: boolean }>('POST', `/api/playlists/${playlistId}/films`, { film_id: filmId }),
  removeFromPlaylist: (playlistId: number, filmId: number) =>
    call<{ removed: boolean }>('DELETE', `/api/playlists/${playlistId}/films/${filmId}`),
  createPlaylist: (body: { name: string; description?: string | null }) =>
    call<PlaylistSummary>('POST', '/api/playlists', body),
  updatePlaylist: (id: number, body: { name?: string }) =>
    call<PlaylistSummary>('PATCH', `/api/playlists/${id}`, body),
  deletePlaylist: (id: number) => call<{ deleted: boolean }>('DELETE', `/api/playlists/${id}`),
  moveFilm: (playlistId: number, filmId: number, position: number) =>
    call<{ moved: boolean }>('POST', `/api/playlists/${playlistId}/films/${filmId}/move`, { position }),
  diary: (cursor?: string | null) => {
    const p = new URLSearchParams();
    if (cursor) p.set('offset', cursor);
    const qs = p.toString();
    return call<Page<DiaryEntry>>('GET', `/api/diary${qs ? `?${qs}` : ''}`);
  },
  updateDiaryEntry: (id: number, body: LogBody) => call<DiaryEntry>('PATCH', `/api/diary/${id}`, body),
  deleteDiaryEntry: (id: number) => call<S['DiaryDeleted']>('DELETE', `/api/diary/${id}`),
  letterboxdStatus: () => call<LetterboxdStatus>('GET', '/api/letterboxd/status'),
  letterboxdSync: () => call<LetterboxdSyncResult>('POST', '/api/letterboxd/sync'),
  recommendations: () => call<Recommendations>('GET', '/api/recommendations'),
  recommendationsRefresh: () => call<{ status: string; batch_id: number }>('POST', '/api/recommendations/refresh'),
  setMood: (prompt: string, once: boolean) =>
    call<{ mood: MoodState }>('POST', '/api/recommendations/mood', { prompt, once }),
  clearMood: () => call<Recommendations>('DELETE', '/api/recommendations/mood'),
  recommendationFeedback: (id: number, body: RecommendationFeedbackBody) =>
    call<S['FeedbackResult']>('POST', `/api/recommendations/${id}/feedback`, body),
  recommendationSeen: async (id: number, body: FilmLogBody): Promise<LogResult> => {
    const { diary_entry_id, lb_sync_state } = await api.recommendationFeedback(id, {
      status: 'seen',
      watched_date: body.watched_date,
      rating: body.rating,
      review: body.review,
      liked: body.liked,
      rewatch: body.rewatch,
      tags: body.tags,
      entry_choice: body.entry_choice,
      entry_id: body.entry_id,
      base: body.base,
    });
    if (diary_entry_id == null || lb_sync_state == null) {
      throw new Error('the seen answer logged no diary entry');
    }
    return { diary_entry_id, lb_sync_state };
  },
  recommendationReason: (id: number, reason: NotInterestedReason) =>
    call<{ item: RecommendationItem | null }>('POST', `/api/recommendations/${id}/reason`, { reason }),
  press: (key: string) => call<{ key: string }>('POST', `/api/remote/key/${encodeURIComponent(key)}`),
  remoteApps: () => call<RemoteApp[]>('GET', '/api/remote/apps'),
  remoteContext: () => call<RemoteContext>('GET', '/api/remote/context'),
  appIconUrl: (id: string) => apiUrl(`/api/remote/apps/${encodeURIComponent(id)}/icon`),
  launchApp: (id: string) => call<{ app_id: string }>('POST', `/api/remote/apps/${encodeURIComponent(id)}/launch`),
  nowPlaying: () => call<NowPlaying>('GET', '/api/now-playing'),
  wake: () => call<WakeStarted>('POST', '/api/tv/wake'),
  toutvTitles: (kind: TouTvKind, cursor?: string | null) => {
    const p = new URLSearchParams({ kind });
    if (cursor) p.set('offset', cursor);
    return call<Page<TouTvTitle>>('GET', `/api/toutv/titles?${p}`, undefined, undefined, { markOffline: false });
  },
  toutvRefresh: () => call<TouTvTitle[]>('POST', '/api/toutv/refresh', undefined, undefined, { markOffline: false }),
  toutvLaunch: (kind: TouTvKind, slug: string) =>
    call<LaunchResult>('POST', `/api/toutv/titles/${kind}/${encodeURIComponent(slug)}/launch`),
  youtubeSearch: (q: string, cursor?: string | null) => {
    const p = new URLSearchParams({ q });
    if (cursor) p.set('cursor', cursor);
    return call<Page<YouTubeVideo>>('GET', `/api/youtube/search?${p}`);
  },
  rentalLaunch: (serviceId: string, contentId: string | null) =>
    call<LaunchResult>('POST', '/api/rentals/launch', { service_id: serviceId, content_id: contentId }),
  youtubeLaunch: (videoId: string) =>
    call<LaunchResult>('POST', `/api/youtube/videos/${encodeURIComponent(videoId)}/launch`),
  devices: () => call<DeviceRecord[]>('GET', '/api/devices'),
  upsertDevice: (mac: string, body: { name?: string | null; location?: string | null; model?: string | null }) =>
    call<DeviceRecord>('PUT', `/api/devices/${encodeURIComponent(mac).replace(/%3A/gi, ':')}`, body),
  deleteDevice: (mac: string) =>
    call<{ deleted: string }>('DELETE', `/api/devices/${encodeURIComponent(mac).replace(/%3A/gi, ':')}`),
  services: () => call<ServiceInfo[]>('GET', '/api/services'),
  setServices: (services: ServiceSave[]) => call<ServiceInfo[]>('PUT', '/api/services', { services }),
};

export const MESSAGES: Record<string, string> = {
  server_unreachable: 'Server unreachable.',
  server_error: 'The server hit an error; please try again.',
  unauthorized: 'Wrong or missing app token. Check Settings.',
  remote_mode: 'The server cannot reach the TV; use the app on home Wi-Fi.',
  tv_unreachable: 'TV not reachable. Is it on and on the same Wi-Fi?',
  tv_control_disabled:
    'The TV refused control. Enable Settings > System > Advanced system settings > Control by mobile apps.',
  letterboxd_unavailable: 'lbd is not installed or not on PATH on the server.',
  letterboxd_error: 'Letterboxd request failed.',
  justwatch_error: 'Could not reach JustWatch.',
  tmdb_unavailable: 'TMDB_API_KEY is not set on the server.',
  tmdb_error: 'The TMDB request failed.',
  toutv_error: 'Could not reach TOU.TV.',
  youtube_error: 'Could not reach YouTube.',
  bad_request: 'Enter a film title.',
  conflict: 'That action is not allowed in the current state.',
  deepseek_unavailable: 'DEEPSEEK_API_KEY is not set on the server.',
  deepseek_error: 'The DeepSeek request failed.',
  db_unreachable: 'The shared database is not reachable. Check this device’s internet connection.',
  sync_disabled: 'Letterboxd sync is off on this device.',
  not_found: 'Not found.',
};

export function describe(e: unknown): string {
  if (e instanceof ApiError) {
    // Offline is owned by the global "You're offline" banner, so there is nothing to put on a
    // per-screen card; an empty (falsy) message keeps every `{#if error}` hidden. The raw fetch/DNS
    // error (which leaks the backend host) goes to the log only.
    if (e.code === 'server_unreachable') {
      console.warn('server unreachable:', e.message);
      return '';
    }
    return `${MESSAGES[e.code] ?? e.code} (${e.message})`;
  }
  if (e instanceof RokuControlDisabled) return `${MESSAGES.tv_control_disabled} (${e.message})`;
  if (e instanceof RokuUnreachable) return `${MESSAGES.tv_unreachable} (${e.message})`;
  return String(e);
}
