import { api, type DiaryEntry, type LetterboxdStatus, type PlaylistEntry, type PlaylistSummary, type PlaylistView, type Recommendations, type TouTvTitle } from './api';
import { createPagedList, type PagedList } from './pagedList.svelte';

// Lists keep their loaded data across the film-detail history step, so Back returns to the exact list
// and scroll position without a loading flash or a network round-trip. Tab switches clear the caches.

export const playlistsCache = $state<{ items: PlaylistSummary[] | null }>({ items: null });
export const diaryCache = $state<{ status: LetterboxdStatus | null }>({ status: null });
export const recommendedCache = $state<{ data: Recommendations | null }>({ data: null });

export const diaryList = createPagedList<DiaryEntry>((next) => api.diary(next));
export const toutvFilmList = createPagedList<TouTvTitle>((next) => api.toutvTitles('film', next));
export const toutvSerieList = createPagedList<TouTvTitle>((next) => api.toutvTitles('serie', next));

// Each playlist keeps its own search and sort, which every page fetch reads; change them, then refresh().
const playlistEntryPages = new Map<number, { list: PagedList<PlaylistEntry>; view: PlaylistView }>();

export function playlistPages(id: number) {
  let pages = playlistEntryPages.get(id);
  if (!pages) {
    const view = $state<PlaylistView>({ query: '', sort: 'position' });
    const list = createPagedList<PlaylistEntry>((next) =>
      api.playlist(id, next, view).then((p) => ({ items: p.items, has_more: p.has_more, next: p.next, total: p.total })),
    );
    pages = { list, view };
    playlistEntryPages.set(id, pages);
  }
  return pages;
}

export const playlistEntriesList = (id: number) => playlistPages(id).list;

export function clearListCaches() {
  playlistsCache.items = null;
  diaryList.reset();
  diaryCache.status = null;
  toutvFilmList.reset();
  toutvSerieList.reset();
  for (const { list } of playlistEntryPages.values()) list.reset();
  playlistEntryPages.clear();
  recommendedCache.data = null;
}
