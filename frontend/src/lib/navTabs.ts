export type View = 'playlists' | 'diary' | 'lookup' | 'toutv' | 'youtube' | 'recommended' | 'nowplaying' | 'remote' | 'settings';

export type TabId = 'home' | 'search' | 'apps' | 'library' | 'remote';

export type Tab = { id: TabId; label: string; view: View };

export const TABS: readonly Tab[] = [
  { id: 'home', label: 'Home', view: 'recommended' },
  { id: 'search', label: 'Search', view: 'lookup' },
  { id: 'apps', label: 'Apps', view: 'toutv' },
  { id: 'library', label: 'Library', view: 'playlists' },
  { id: 'remote', label: 'Remote', view: 'remote' },
];

const TAB_FOR_VIEW: Record<View, TabId | null> = {
  recommended: 'home',
  lookup: 'search',
  toutv: 'apps',
  youtube: 'apps',
  playlists: 'library',
  diary: 'library',
  remote: 'remote',
  nowplaying: null,
  settings: null,
};

const TITLE_FOR_VIEW: Record<View, string> = {
  recommended: 'Home',
  lookup: 'Search',
  toutv: 'Apps',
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
export type AppsView = 'toutv' | 'youtube';

export function isLibraryView(view: View): view is LibraryView {
  return view === 'playlists' || view === 'diary';
}

export function isAppsView(view: View): view is AppsView {
  return view === 'toutv' || view === 'youtube';
}
