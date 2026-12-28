import { connectivity } from './connectivity.svelte';
import { loadSettings } from './settings';
import { RokuControlDisabled, RokuUnreachable } from './roku';

export type PlanKind = 'deep_link' | 'open';

export type Plan = {
  service_id: string;
  service_name: string;
  kind: PlanKind;
  channel_id: string;
  content_id: string | null;
  media_type: string | null;
  post_launch_key: string | null;
  link_source: 'manual' | 'auto' | null;
};

export type Film = {
  id: number;
  letterboxd_slug: string;
  title: string;
  year: number | null;
  poster_url: string | null;
  runtime: number | null;
  director: string | null;
  tmdb_id: number | null;
};
export type FilmDetails = {
  overview: string | null;
  cast: string[];
  trailer_key: string | null;
  french_title: string | null;
  genres: string[];
  countries: string[];
  imdb_score: number | null;
  imdb_votes: number | null;
  tmdb_score: number | null;
  jw_score: number | null;
};
export type MyEntry = { watched_date: string; rating: number | null; liked: boolean; review_text: string | null };

export type RemoteApp = { id: string; name: string; subscribed: boolean };
export type NowPlaying = {
  app: { id: string; name: string } | null;
  state: string;
  position_s: number | null;
  duration_s: number | null;
};

export type WatchOption = { service_name: string; subscribed: boolean; vf: boolean };
export type RentalOffer = {
  service_id: string;
  service_name: string;
  kind: 'rent' | 'buy';
  price: string;
  qualities: string[];
  vf: boolean;
};
export type FilmDetail = {
  film: Film;
  plans: Plan[];
  where_to_watch: WatchOption[];
  rentals: RentalOffer[];
  /** Video id of the film on YouTube's store (rent/buy), which JustWatch never lists. */
  youtube_rental: string | null;
  details: FilmDetails;
  my_entry: MyEntry | null;
};
export type SearchHit = {
  title: string;
  year: number | null;
  poster_url: string | null;
  tmdb_id: number;
  justwatch_id: string;
  available: string[];
  seen: boolean;
  rating: number | null;
  liked: boolean;
};
export type Page<T> = {
  items: T[];
  has_more: boolean;
  next: string | null;
  total: number | null;
};
export type PlaylistEntry = Film & { position: number };
export type SearchResult = Page<SearchHit>;

export type Session = {
  id: number;
  film_id: number;
  service_id: string | null;
  plan: string;
  status: 'playing' | 'finished' | 'unfinished' | 'not_watched';
  started_at: string;
  last_position_s: number | null;
  duration_s: number | null;
  launch_check: 'pending' | 'ok' | 'failed';
  /** Matched by hand ("Match a film") rather than launched by tvhub. */
  manual: 0 | 1;
  title: string;
  poster_url: string | null;
  /** TMDB backdrop (w780); null when not fetched yet or TMDB has none. */
  backdrop_url: string | null;
  year: number | null;
  runtime: number | null;
  channel_id: string | null;
};
/** What the library knows about the open session's film. */
export type SessionLibrary = { my_entry: MyEntry | null; playlists: string[] };

export type OpenSession = Session & { library: SessionLibrary };

export type CurrentSessions = { open: OpenSession | null; continue_watching: Session[] };

export type TvState = 'connected' | 'unreachable' | 'control_disabled' | 'remote';
export type PostLaunch = { key: string; settle_s: number; attempts: number; retry_s: number };
export type EcpAction = {
  channel_id: string;
  params: Record<string, string> | null;
  post_launch: PostLaunch | null;
  verify_delay_s?: number | null;
  channel_timeout_s?: number;
  channel_poll_s?: number;
  player_poll_s?: number;
};
export type LaunchResult = {
  plan: Plan;
  session_id: number | null;
  action: EcpAction | null;
};
export type RemoteContext = { subscribed_channels: string[] };
export type LogBody = {
  watched_date: string;
  rating: number | null;
  review: string | null;
  liked: boolean;
  rewatch: boolean;
  tags: string[];
};
/** 'dirty': a rewatch overwrote an entry already on Letterboxd. */
export type LogResult = { diary_entry_id: number; lb_sync_state: 'pending' | 'dirty' };
export type LetterboxdStatus = { enabled: boolean; counts: Record<string, number> };
export type LetterboxdSyncResult = { synced: number; failed: { id: number; error: string }[] };

export type DeviceRecord = {
  mac: string;
  name: string | null;
  location: string | null;
  model: string | null;
  updated_at: string;
};
export type ServiceInfo = {
  id: string;
  name: string;
  channel_id: string | null;
  app_name_re: string;
  deep_linkable: boolean;
  subscribed: boolean;
  priority: number;
};
export type ServiceSave = { id: string; channel_id?: string };

export type PlaylistSummary = {
  id: number;
  name: string;
  description: string | null;
  film_count: number;
  poster_url: string | null;
};
export type PlaylistDetail = Page<PlaylistEntry> & { playlist: PlaylistSummary };
export type PlaylistSort = 'position' | 'title' | 'year' | 'added';
export type PlaylistView = { query: string; sort: PlaylistSort };
export type TouTvKind = 'film' | 'serie';
export type TouTvTitle = {
  kind: TouTvKind;
  slug: string;
  key: string;
  title: string;
  info: string;
  tier: string;
  /** Landscape card art; "" when TOU.TV has none. */
  image_url: string;
  tmdb_id: number | null;
  year: number | null;
  poster_url: string | null;
};
export type YouTubeVideo = { video_id: string; title: string; channel: string; thumbnail_url: string };
export type DiaryEntry = {
  id: number;
  film_id: number;
  watched_date: string;
  rating: number | null;
  liked: number;
  rewatch: number;
  review_text: string | null;
  tags: string | null;
  origin: string;
  lb_sync_state: string;
  title: string;
  year: number | null;
  letterboxd_slug: string;
  poster_url: string | null;
};

export type RecommendationSource = 'llm' | 'tmdb' | 'letterboxd' | 'both';
export type RecommendationSlot = 'new' | 'gem' | 'classic';
export type RecommendationItem = {
  id: number;
  batch_id: number;
  position: number;
  film_id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  available: string | null;
  source: RecommendationSource;
  score: number;
  reason: string;
  slot: RecommendationSlot | null;
  taste_score: number | null;
  director_boost: number | null;
  llm_rank_score: number | null;
  ranker_fit: number | null;
  vote_average: number | null;
  vote_count: number | null;
  feedback_reason: 'known' | 'weak' | null;
  feedback: 'seen' | 'not_seen' | 'dismissed' | null;
  feedback_at: string | null;
  batch_created_at?: string;
};
export type RecommendationStats = {
  drops: Record<string, number>;
  slots: Record<RecommendationSlot, number>;
  degraded: boolean;
};
export type RecommendationBatch = {
  id: number;
  created_at: string;
  status: string;
  model: string | null;
  error: string | null;
  note: string | null;
  stats: RecommendationStats | null;
};
export type MoodState = {
  prompt: string;
  once: boolean;
  parsed: {
    anchors: string[];
    genres: string[];
    keywords: [number, string][];
    era: [number | null, number | null] | null;
    runtime_max: number | null;
    countries: string[];
    popularity: string | null;
    vibe: string | null;
  } | null;
  loosened: string[];
  status: 'parsing' | 'filling' | 'ok' | 'error';
  error: string | null;
};
export type Recommendations = {
  status: 'running' | 'ok' | 'failed' | null;
  error: string | null;
  last_error: string | null;
  /** When the currently running batch started; null when no rebuild is running. */
  running_since: string | null;
  batch: RecommendationBatch | null;
  items: RecommendationItem[];
  maybe_later: RecommendationItem[];
  queue_size: number;
  mood: MoodState | null;
};
export type SimilarFilm = {
  film_id: number | null;
  tmdb_id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  available: string[] | null;
};
export type LovedFilm = {
  film_id: number;
  tmdb_id: number;
  title: string;
  year: number | null;
  poster_url: string | null;
  rating: number;
};
export type FilmSimilar = {
  seen: boolean;
  similar: SimilarFilm[];
  loved: LovedFilm[];
};
export type NotInterestedReason = 'known' | 'mood' | 'weak';
export type RecommendationFeedbackBody = {
  status: 'seen' | 'not_seen' | 'dismissed';
  watched_date?: string;
  rating?: number | null;
  review?: string | null;
  liked?: boolean;
  rewatch?: boolean;
  tags?: string[];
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
let onUnauthorized: () => void = () => {};
export function setUnauthorizedHandler(fn: () => void) {
  onUnauthorized = fn;
}

export function apiUrl(path: string): string {
  return loadSettings().baseUrl + path;
}

async function request<T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: BodyInit, contentType?: string): Promise<T> {
  const { token } = loadSettings();
  const headers: Record<string, string> = {};
  if (contentType) headers['content-type'] = contentType;
  if (token) headers['authorization'] = `Bearer ${token}`;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new ApiError(0, 'server_unreachable', 'timed out')), TIMEOUT_MS);
  });
  let res: Response;
  try {
    res = await Promise.race([fetch(apiUrl(path), { method, headers, body }), timeout]);
  } catch (e) {
    if (e instanceof ApiError) {
      if (e.code === 'server_unreachable') connectivity.offline = true;
      throw e;
    }
    connectivity.offline = true;
    throw new ApiError(0, 'server_unreachable', String(e));
  } finally {
    clearTimeout(timer);
  }
  if (res.status === 401) onUnauthorized();
  try {
    const data = await parse<T>(res);
    connectivity.offline = false;
    return data;
  } catch (e) {
    if (e instanceof ApiError && e.code === 'server_unreachable') connectivity.offline = true;
    throw e;
  }
}

const call = <T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, body?: unknown) =>
  request<T>(method, path, body === undefined ? undefined : JSON.stringify(body), body === undefined ? undefined : 'application/json');

export const api = {
  health: () => call<{ tv: TvState }>('GET', '/api/health'),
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
  log: (id: number, body: LogBody) => call<LogResult>('POST', `/api/sessions/${id}/log`, body),
  logFilm: (filmId: number, body: LogBody) => call<LogResult>('POST', `/api/films/${filmId}/log`, body),
  close: (id: number, status: 'unfinished' | 'not_watched') =>
    call<Session>('POST', `/api/sessions/${id}/close`, { status }),
  launchCheck: (
    id: number,
    body: { ok: boolean; position_s: number | null; duration_s: number | null; link_source: string | null },
  ) => call<Session>('POST', `/api/sessions/${id}/launch-check`, body),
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
  letterboxdStatus: () => call<LetterboxdStatus>('GET', '/api/letterboxd/status'),
  letterboxdSync: () => call<LetterboxdSyncResult>('POST', '/api/letterboxd/sync'),
  recommendations: () => call<Recommendations>('GET', '/api/recommendations'),
  recommendationsRefresh: () => call<{ status: string; batch_id: number }>('POST', '/api/recommendations/refresh'),
  setMood: (prompt: string, once: boolean) =>
    call<{ mood: MoodState }>('POST', '/api/recommendations/mood', { prompt, once }),
  clearMood: () => call<Recommendations>('DELETE', '/api/recommendations/mood'),
  recommendationFeedback: async (id: number, body: RecommendationFeedbackBody): Promise<LogResult> => {
    const res = await call<{ lb_sync_state?: LogResult['lb_sync_state']; diary_entry_id?: number }>(
      'POST',
      `/api/recommendations/${id}/feedback`,
      body,
    );
    return {
      diary_entry_id: res.diary_entry_id ?? 0,
      lb_sync_state: res.lb_sync_state ?? 'pending',
    };
  },
  recommendationReason: (id: number, reason: NotInterestedReason) =>
    call<{ item: RecommendationItem | null }>('POST', `/api/recommendations/${id}/reason`, { reason }),
  press: (key: string) => call<{ key: string }>('POST', `/api/remote/key/${encodeURIComponent(key)}`),
  remoteApps: () => call<RemoteApp[]>('GET', '/api/remote/apps'),
  remoteContext: () => call<RemoteContext>('GET', '/api/remote/context'),
  appIconUrl: (id: string) => apiUrl(`/api/remote/apps/${encodeURIComponent(id)}/icon`),
  launchApp: (id: string) => call<{ app_id: string }>('POST', `/api/remote/apps/${encodeURIComponent(id)}/launch`),
  nowPlaying: () => call<NowPlaying>('GET', '/api/now-playing'),
  toutvTitles: (kind: TouTvKind, cursor?: string | null) => {
    const p = new URLSearchParams({ kind });
    if (cursor) p.set('offset', cursor);
    return call<Page<TouTvTitle>>('GET', `/api/toutv/titles?${p}`);
  },
  toutvRefresh: () => call<TouTvTitle[]>('POST', '/api/toutv/refresh'),
  toutvLaunch: (kind: TouTvKind, slug: string) =>
    call<LaunchResult>('POST', `/api/toutv/titles/${kind}/${encodeURIComponent(slug)}/launch`),
  youtubeSearch: (q: string, cursor?: string | null) => {
    const p = new URLSearchParams({ q });
    if (cursor) p.set('cursor', cursor);
    return call<Page<YouTubeVideo>>('GET', `/api/youtube/search?${p}`);
  },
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
