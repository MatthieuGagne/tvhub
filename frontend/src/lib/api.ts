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
  verified: boolean;
};

export type Film = {
  id: number;
  letterboxd_slug: string;
  title: string;
  year: number | null;
  poster_url: string | null;
  runtime: number | null;
  director: string | null;
};

export type RemoteApp = { id: string; name: string; subscribed: boolean };
export type NowPlaying = {
  app: { id: string; name: string } | null;
  state: string;
  position_s: number | null;
  duration_s: number | null;
  film: { session_id: number; title: string; poster_url: string | null } | null;
};

export type WatchOption = { service_name: string; subscribed: boolean };
export type FilmDetail = { film: Film; plans: Plan[]; where_to_watch: WatchOption[] };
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
export type SearchResult = { results: SearchHit[] };

export type Session = {
  id: number;
  film_id: number;
  service_id: string;
  plan: string;
  status: 'playing' | 'finished' | 'unfinished' | 'not_watched';
  started_at: string;
  last_position_s: number | null;
  duration_s: number | null;
  launch_check: 'pending' | 'ok' | 'failed';
  title: string;
  poster_url: string | null;
};

export type TvState = 'connected' | 'unreachable' | 'control_disabled';
export type LogBody = {
  watched_date: string;
  rating: number | null;
  review: string | null;
  liked: boolean;
  rewatch: boolean;
  tags: string[];
};
export type LogResult = { diary_entry_id: number; post_state: 'posted' | 'pending'; error: string | null };

export type ImportStatus = { imported: boolean; imported_at: string | null };
export type PlaylistSummary = {
  id: number;
  name: string;
  description: string | null;
  film_count: number;
  poster_url: string | null;
};
export type PlaylistDetail = { playlist: PlaylistSummary; entries: (Film & { position: number })[] };
export type ImportResult = {
  playlists: PlaylistSummary[];
  playlist_count: number;
  film_count: number;
  diary_count: number;
};
export type TouTvKind = 'film' | 'serie';
export type TouTvTitle = {
  kind: TouTvKind;
  slug: string;
  key: string;
  title: string;
  info: string;
  tier: string;
};
export type DiaryEntry = {
  id: number;
  watched_date: string;
  rating: number | null;
  liked: number;
  rewatch: number;
  review_text: string | null;
  tags: string | null;
  letterboxd_url: string | null;
  origin: string;
  post_state: string;
  title: string;
  year: number | null;
  letterboxd_slug: string;
  poster_url: string | null;
};

export type RecommendationSource = 'llm' | 'letterboxd' | 'both';
export type RecommendationItem = {
  id: number;
  batch_id: number;
  position: number;
  film_id: number | null;
  letterboxd_slug: string;
  title: string;
  year: number | null;
  poster_url: string | null;
  available: string | null;
  source: RecommendationSource;
  score: number;
  lbd_score: number | null;
  llm_confidence: number | null;
  reason: string;
  feedback: 'seen' | 'not_seen' | 'dismissed' | null;
  feedback_at: string | null;
  batch_created_at?: string;
};
export type RecommendationBatch = {
  id: number;
  created_at: string;
  status: string;
  model: string | null;
  error: string | null;
};
export type Recommendations = {
  status: 'running' | 'ok' | 'failed' | null;
  error: string | null;
  last_error: string | null;
  batch: RecommendationBatch | null;
  items: RecommendationItem[];
  maybe_later: RecommendationItem[];
};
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
    const detail = typeof data?.detail === 'string' ? data.detail : JSON.stringify(data?.detail ?? res.statusText);
    throw new ApiError(res.status, data?.error ?? `http_${res.status}`, detail);
  }
  return data as T;
}

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: body === undefined ? undefined : { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return parse<T>(res);
}

async function upload<T>(path: string, file: File): Promise<T> {
  const form = new FormData();
  form.append('file', file);
  return parse<T>(await fetch(path, { method: 'POST', body: form }));
}

export const api = {
  health: () => call<{ tv: TvState }>('GET', '/api/health'),
  film: (ref: string) => call<FilmDetail>('GET', `/api/films?ref=${encodeURIComponent(ref)}`),
  search: (q: string) => call<SearchResult>('GET', `/api/search?q=${encodeURIComponent(q)}`),
  play: (filmId: number, plan: Plan) =>
    call<{ session_id: number; plan: Plan }>('POST', `/api/films/${filmId}/play`, {
      service_id: plan.service_id,
      kind: plan.kind,
    }),
  session: (id: number) => call<Session>('GET', `/api/sessions/${id}`),
  prompt: () => call<Session | null>('GET', '/api/prompt'),
  log: (id: number, body: LogBody) => call<LogResult>('POST', `/api/sessions/${id}/log`, body),
  close: (id: number, status: 'unfinished' | 'not_watched') =>
    call<Session>('POST', `/api/sessions/${id}/close`, { status }),
  importStatus: () => call<ImportStatus>('GET', '/api/import/status'),
  importExport: (file: File) => upload<ImportResult>('/api/import', file),
  playlists: () => call<PlaylistSummary[]>('GET', '/api/playlists'),
  playlist: (id: number) => call<PlaylistDetail>('GET', `/api/playlists/${id}`),
  addToPlaylist: (playlistId: number, filmId: number) =>
    call<{ added: boolean }>('POST', `/api/playlists/${playlistId}/films`, { film_id: filmId }),
  diary: () => call<DiaryEntry[]>('GET', '/api/diary'),
  recommendations: () => call<Recommendations>('GET', '/api/recommendations'),
  recommendationsRefresh: () => call<{ status: string; batch_id: number }>('POST', '/api/recommendations/refresh'),
  recommendationFeedback: async (id: number, body: RecommendationFeedbackBody): Promise<LogResult> => {
    const res = await call<{
      post_state?: 'posted' | 'pending';
      diary_entry_id?: number;
      error?: string | null;
    }>('POST', `/api/recommendations/${id}/feedback`, body);
    return {
      diary_entry_id: res.diary_entry_id ?? 0,
      post_state: res.post_state ?? 'posted',
      error: res.error ?? null,
    };
  },
  press: (key: string) => call<{ key: string }>('POST', `/api/remote/key/${encodeURIComponent(key)}`),
  remoteApps: () => call<RemoteApp[]>('GET', '/api/remote/apps'),
  appIconUrl: (id: string) => `/api/remote/apps/${encodeURIComponent(id)}/icon`,
  launchApp: (id: string) => call<{ app_id: string }>('POST', `/api/remote/apps/${encodeURIComponent(id)}/launch`),
  nowPlaying: () => call<NowPlaying>('GET', '/api/now-playing'),
  toutvTitles: (kind: TouTvKind) => call<TouTvTitle[]>('GET', `/api/toutv/titles?kind=${kind}`),
  toutvRefresh: () => call<TouTvTitle[]>('POST', '/api/toutv/refresh'),
  toutvLaunch: (kind: TouTvKind, slug: string) =>
    call<{ slug: string; kind: TouTvKind }>(
      'POST',
      `/api/toutv/titles/${kind}/${encodeURIComponent(slug)}/launch`,
    ),
};

const MESSAGES: Record<string, string> = {
  tv_unreachable: 'TV not reachable. Is it on and on the same Wi-Fi?',
  tv_control_disabled:
    'The TV refused control. Enable Settings > System > Advanced system settings > Control by mobile apps.',
  letterboxd_unavailable: 'lbd is not installed or not on PATH on the server.',
  letterboxd_error: 'Letterboxd request failed.',
  justwatch_error: 'Could not reach JustWatch.',
  toutv_error: 'Could not reach TOU.TV.',
  bad_request: 'Enter a film title or a Letterboxd link.',
  conflict: 'That action is not allowed in the current state.',
  deepseek_unavailable: 'DEEPSEEK_API_KEY is not set on the server.',
  deepseek_error: 'The DeepSeek request failed.',
  db_unreachable: 'The shared database is not reachable. Check this device’s internet connection.',
};

export function describe(e: unknown): string {
  if (e instanceof ApiError) return `${MESSAGES[e.code] ?? e.code} (${e.message})`;
  return String(e);
}
