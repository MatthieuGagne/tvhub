import { api, type DiaryEntry, type LetterboxdStatus, type PlaylistEntry, type PlaylistSummary, type Recommendations, type TouTvTitle } from './api';
import { createPagedList, type PagedList } from './pagedList.svelte';

// Lists keep their loaded data across the film-detail history step, so Back returns to the exact list
// and scroll position without a loading flash or a network round-trip. Tab switches clear the caches.

export const playlistsCache = $state<{ items: PlaylistSummary[] | null }>({ items: null });
export const diaryCache = $state<{ entries: DiaryEntry[] | null; status: LetterboxdStatus | null }>({
  entries: null,
  status: null,
});
export const recommendedCache = $state<{ data: Recommendations | null }>({ data: null });

export const diaryList = createPagedList<DiaryEntry>((next) => api.diary(next));
export const toutvFilmList = createPagedList<TouTvTitle>((next) => api.toutvTitles('film', next));
export const toutvSerieList = createPagedList<TouTvTitle>((next) => api.toutvTitles('serie', next));

const playlistEntryPages = new Map<number, PagedList<PlaylistEntry>>();

export function playlistEntriesList(id: number) {
  let list = playlistEntryPages.get(id);
  if (!list) {
    list = createPagedList<PlaylistEntry>((next) =>
      api.playlist(id, next).then((p) => ({ items: p.items, has_more: p.has_more, next: p.next, total: p.total })),
    );
    playlistEntryPages.set(id, list);
  }
  return list;
}

export function clearListCaches() {
  playlistsCache.items = null;
  diaryList.reset();
  diaryCache.entries = null;
  diaryCache.status = null;
  toutvFilmList.reset();
  toutvSerieList.reset();
  for (const list of playlistEntryPages.values()) list.reset();
  playlistEntryPages.clear();
  recommendedCache.data = null;
}
