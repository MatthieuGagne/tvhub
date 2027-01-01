import type { FilmOpen, FilmOrigin } from './filmOrigin';
import { clearListCaches } from './listCache.svelte';
import { lookup, type LookupSnapshot } from './lookupState.svelte';
import { createNav, type Nav } from './nav';
import { isLibraryView, isSearchView, type LibraryView, type SearchView, type View } from './navTabs';

// Which screen the app shows and how the user moves between them, on top of the `nav` back stack.
// App.svelte renders `view` and calls these transitions; the rules live here so they can be tested headless.

// The first screen: Back from any tab returns here, and Back from here leaves the app.
const START: View = 'all';

type ScreenState = {
  view: View;
  playlist: number | null;
  lookup: LookupSnapshot;
};

export class Screens {
  view = $state<View>(START);
  /** The playlist open inside the Playlists screen, or null for the list of playlists. */
  playlist = $state<number | null>(null);
  readonly nav: Nav<ScreenState>;
  readonly #onChange: () => void;

  constructor(opts: { storage?: Storage | null; version?: string; onChange?: () => void }) {
    this.#onChange = opts.onChange ?? (() => {});
    this.nav = createNav<ScreenState>({
      root: this.#snapshot(),
      onRestore: (s) => this.#apply(s),
      storage: opts.storage,
      version: opts.version,
    });
    this.#apply(this.nav.top());
  }

  #snapshot(): ScreenState {
    return { view: this.view, playlist: this.playlist, lookup: lookup.snapshot() };
  }

  #apply(s: ScreenState) {
    this.view = s.view;
    this.playlist = s.playlist ?? null;
    lookup.restore(s.lookup);
    this.#onChange();
  }

  /** Records the current screen's in-place changes (e.g. a YouTube search) without adding history. */
  update(): Promise<void> {
    return this.nav.replace(this.#snapshot());
  }

  back = (): Promise<void> => this.nav.back();

  /** Android Back, called by MainActivity: goes back one entry, or returns false at the first screen so Android closes the app. */
  handleBack = (): boolean => {
    if (this.nav.depth() === 0) return false;
    void this.nav.back();
    return true;
  };

  /**
   * Opens a tab. Tabs sit one step above the first screen, so Back from any tab goes there; tapping the
   * current tab again returns to its top. Leaving for another tab drops the cached lists.
   */
  go = async (next: View) => {
    if (this.view === next && this.nav.depth() === (next === START ? 0 : 1)) return;
    this.nav.saveScroll();
    await this.nav.backToRoot();
    clearListCaches();
    if (next === START) return;
    this.view = next;
    this.playlist = null;
    await this.nav.push(this.#snapshot());
  }

  /**
   * Switches between segments of one tab (Library: playlists/diary; Apps: toutv/youtube). On the tab's own
   * entry it replaces that entry instead of stacking more history; anywhere else it opens the tab.
   */
  switchSegment = async (next: LibraryView | SearchView) => {
    if (this.view === next) return;
    const sameTab = isLibraryView(next) ? isLibraryView(this.view) : isSearchView(this.view);
    if (!sameTab || this.nav.depth() > 1) return this.go(next);
    this.nav.saveScroll();
    this.view = next;
    this.playlist = null;
    await this.nav.replace(this.#snapshot());
  }

  /** The gear toggles Settings; it is its own screen, so closing it is Back. */
  toggleSettings() {
    if (this.view === 'settings') void this.nav.back();
    else this.openSettings();
  }

  openSettings = () => {
    if (this.view === 'settings') return;
    this.nav.saveScroll();
    this.view = 'settings';
    void this.nav.push(this.#snapshot());
  }

  openPlaylist = (id: number) => {
    this.nav.saveScroll();
    this.playlist = id;
    void this.nav.push(this.#snapshot());
  }

  /**
   * Opens the single film-detail screen as a history step: it renders at once from the list's data, refreshes
   * in the background, and Back returns to the origin list and scroll. The refreshed detail is written into
   * the film's entry only while that film is still on screen, so a late response never overwrites the entry
   * of a screen the user moved to meanwhile.
   */
  openFilm = async (open: FilmOpen, origin: FilmOrigin | null) => {
    this.nav.saveScroll();
    this.view = 'lookup';
    this.#onChange();
    const key = lookup.openFilm(open, origin);
    void this.nav.push(this.#snapshot());
    await lookup.refreshFilm(key);
    if (this.view === 'lookup' && lookup.film?.key === key) await this.nav.replace(this.#snapshot());
  }

  dispose() {
    this.nav.dispose();
  }
}
