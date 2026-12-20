import type {
  DiaryEntry,
  LetterboxdStatus,
  PlaylistDetail,
  PlaylistSummary,
  Recommendations,
} from './api';

// Lists keep their loaded data across the film-detail history step, so Back returns to the exact list
// and scroll position without a loading flash or a network round-trip. Tab switches clear the caches.

export const playlistsCache = $state<{ items: PlaylistSummary[] | null }>({ items: null });
export const playlistDetailCache = $state<{ details: Record<number, PlaylistDetail> }>({ details: {} });
export const diaryCache = $state<{ entries: DiaryEntry[] | null; status: LetterboxdStatus | null }>({
  entries: null,
  status: null,
});
export const recommendedCache = $state<{ data: Recommendations | null }>({ data: null });

export function clearListCaches() {
  playlistsCache.items = null;
  playlistDetailCache.details = {};
  diaryCache.entries = null;
  diaryCache.status = null;
  recommendedCache.data = null;
}
