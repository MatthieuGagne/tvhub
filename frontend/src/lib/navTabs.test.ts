import { describe, expect, it } from 'vitest';
import { isLibraryView, tabForView, TABS, titleForView, type View } from './navTabs';

describe('bottom navigation tabs', () => {
  it('keeps the five destinations in order and never repeats a view', () => {
    expect(TABS.map((t) => t.id)).toEqual(['home', 'search', 'toutv', 'library', 'remote']);
    expect(TABS.map((t) => t.label)).toEqual(['Home', 'Search', 'TOU.TV', 'Library', 'Remote']);
    expect(new Set(TABS.map((t) => t.view)).size).toBe(TABS.length);
  });

  it('maps every tab view back to its own tab', () => {
    for (const tab of TABS) expect(tabForView(tab.view)).toBe(tab.id);
  });

  it('maps Library sub-views to the Library tab', () => {
    expect(tabForView('playlists')).toBe('library');
    expect(tabForView('diary')).toBe('library');
    expect(isLibraryView('playlists')).toBe(true);
    expect(isLibraryView('diary')).toBe(true);
    expect(isLibraryView('lookup')).toBe(false);
  });

  it('leaves Now Playing and Settings without an active tab', () => {
    expect(tabForView('nowplaying')).toBeNull();
    expect(tabForView('settings')).toBeNull();
  });

  it('titles each screen for the top bar', () => {
    const expected: Record<View, string> = {
      recommended: 'Home',
      lookup: 'Search',
      toutv: 'TOU.TV',
      playlists: 'Library',
      diary: 'Library',
      remote: 'Remote',
      nowplaying: 'Now Playing',
      settings: 'Settings',
    };
    for (const [view, title] of Object.entries(expected)) expect(titleForView(view as View)).toBe(title);
  });
});
