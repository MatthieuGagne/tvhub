export type View = 'playlists' | 'diary' | 'lookup' | 'toutv' | 'recommended' | 'nowplaying' | 'remote' | 'settings';

export type TabId = 'home' | 'search' | 'toutv' | 'library' | 'remote';

export type Tab = { id: TabId; label: string; view: View };

export const TABS: readonly Tab[] = [
  { id: 'home', label: 'Home', view: 'recommended' },
  { id: 'search', label: 'Search', view: 'lookup' },
  { id: 'toutv', label: 'TOU.TV', view: 'toutv' },
  { id: 'library', label: 'Library', view: 'playlists' },
  { id: 'remote', label: 'Remote', view: 'remote' },
];

const TAB_FOR_VIEW: Record<View, TabId | null> = {
  recommended: 'home',
  lookup: 'search',
  toutv: 'toutv',
  playlists: 'library',
  diary: 'library',
  remote: 'remote',
  nowplaying: null,
  settings: null,
};

const TITLE_FOR_VIEW: Record<View, string> = {
  recommended: 'Home',
  lookup: 'Search',
  toutv: 'TOU.TV',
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

export function isLibraryView(view: View): view is 'playlists' | 'diary' {
  return view === 'playlists' || view === 'diary';
}
