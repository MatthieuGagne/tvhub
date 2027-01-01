export type SearchView = 'all' | 'lookup' | 'toutv';

export type View =
  | 'playlists'
  | 'diary'
  | 'all'
  | 'lookup'
  | 'toutv'
  | 'youtube'
  | 'recommended'
  | 'nowplaying'
  | 'remote'
  | 'settings';

export type TabId = 'home' | 'search' | 'apps' | 'library' | 'remote';

export type Tab = { id: TabId; label: string; view: View };

export const TABS: readonly Tab[] = [
  { id: 'home', label: 'Home', view: 'recommended' },
  { id: 'search', label: 'Search', view: 'all' },
  { id: 'apps', label: 'Apps', view: 'youtube' },
  { id: 'library', label: 'Library', view: 'playlists' },
  { id: 'remote', label: 'Remote', view: 'remote' },
];

const TAB_FOR_VIEW: Record<View, TabId | null> = {
  recommended: 'home',
  all: 'search',
  lookup: 'search',
  toutv: 'search',
  youtube: 'apps',
  playlists: 'library',
  diary: 'library',
  remote: 'remote',
  nowplaying: null,
  settings: null,
};

const TITLE_FOR_VIEW: Record<View, string> = {
  recommended: 'Home',
  all: 'Search',
  lookup: 'Search',
  toutv: 'Search',
  youtube: 'Apps',
  playlists: 'Library',
  diary: 'Library',
  remote: 'Remote',
  nowplaying: 'Now Playing',
  settings: 'Settings',
};

export function tabForView(view: View): TabId | null {
  return TAB_FOR_VIEW[view];
}

export function titleForView(view: View): string {
  return TITLE_FOR_VIEW[view];
}

export type LibraryView = 'playlists' | 'diary';
export type AppsView = 'youtube';

export function isLibraryView(view: View): view is LibraryView {
  return view === 'playlists' || view === 'diary';
}

export function isSearchView(view: View): view is SearchView {
  return view === 'all' || view === 'lookup' || view === 'toutv';
}

export function isAppsView(view: View): view is AppsView {
  return view === 'youtube';
}
