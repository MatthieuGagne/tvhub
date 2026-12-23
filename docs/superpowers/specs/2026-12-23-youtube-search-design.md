# YouTube Search on the TV — Design

**Date:** 2026-12-23 · **Issue:** #74 · **TV:** Sharp LC-65LBU591C, Roku OS 16.0.4

## Goal

From tvhub (web and Android), type a YouTube query on the phone and launch the chosen video on the TV — no Roku remote typing.

## Approach

Search inside tvhub with the YouTube Data API v3 (`search.list`), then deep-link the chosen video to the Roku YouTube channel (`POST /launch/837?contentId=<videoId>&mediaType=movie`). This is the decision already recorded in #74's research: ECP typing is fragile (blind key sequence left YouTube), and ECP global search opens Roku search, not YouTube's.

## Components

| Component | File | Responsibility |
|---|---|---|
| `YouTubeVideo` model | `src/tvhub/models.py` | `video_id`, `title`, `channel`, `thumbnail_url` |
| `YouTube` client | `src/tvhub/youtube.py` | `search(query) -> list[YouTubeVideo]` via Data API v3 |
| Config | `src/tvhub/config.py` | `youtube_api_key` from `YOUTUBE_API_KEY` (env or `.env`) |
| Hub | `src/tvhub/core.py` | `youtube_search(query)`, `launch_youtube(video_id)` |
| CLI factory | `src/tvhub/cli/common.py` | `make_youtube(config)` |
| API | `src/tvhub/api.py` | `GET /api/youtube/search`, `POST /api/youtube/videos/{video_id}/launch` |
| Frontend API | `frontend/src/lib/api.ts` | `YouTubeVideo` type, `youtubeSearch`, `youtubeLaunch` |
| Frontend launch | `frontend/src/lib/tv.ts` | `youtubeLaunch(videoId)` (direct vs remote mode) |
| Frontend UI | `frontend/src/lib/YouTube.svelte` | search box → thumbnail cards → tap to play |
| Frontend nav | `frontend/src/lib/navTabs.ts`, `frontend/src/App.svelte` | the bottom-nav **"Apps"** tab hosts TOU.TV and YouTube behind a segmented control (like Library's Playlists/Diary); the dock stays at 5 tabs |

## Data flow

1. User taps **Apps**, then **YouTube**, and types a query.
2. Frontend → `GET /api/youtube/search?q=`.
3. Backend → Data API `search.list` (`part=snippet`, `type=video`, `maxResults=20`) → `[{video_id, title, channel, thumbnail_url}]`.
4. User taps a result.
5. Frontend → `POST /api/youtube/videos/{video_id}/launch`.
6. Backend deep-links the Roku: `/launch/837?contentId=<video_id>&mediaType=movie`. In remote mode it returns the `action` for the phone to execute instead (same shape as `launch_toutv`).

## Profile picker (deferred to on-TV testing)

YouTube shows its "Who's watching?" picker on every launch; nothing skips it. Picking the highlighted profile takes one `Select`. YouTube gives ECP no loading signal (active-app reports `837` and the player reports `close` throughout loading), so a fixed-delay auto-`Select` is a blind guess — the issue's research already observed "pressed keys too early and left YouTube".

The launch flow is deliberately **separate** from profile selection so the choice stays a one-line change:

- **v1:** launch only; the existing Remote screen sends `Select`/OK by hand.
- **If wanted during testing:** either set `post_launch_key="Select"` on the YouTube rule in `resolver.py` (Plex already demonstrates the settle/attempts/retry pattern), or add a "tap to continue" button in the YouTube screen.

The decision is deferred to testing on the real TV.

## Error handling

- Empty query → `ValueError` → 400.
- Missing key / unreachable / HTTP error / malformed JSON / malformed entry → `YouTubeError` → 502 `youtube_error` (added to `_ERRORS` in `api.py`, mirroring `TouTvError`).

## Secrets (user action — never agent-handled)

The user creates a YouTube Data API v3 key and stores it as the gcloud secret `youtube-key`, injected as `YOUTUBE_API_KEY` via the existing `--set-secrets` mechanism. Quota: 10,000 units/day, `search.list` = 100 units → ~100 searches/day.

## Testing

- `tests/test_youtube.py` — client against `httpx.MockTransport` (modeled on `test_toutv.py`).
- `tests/stub_youtube.py` — stub for Hub/API tests (modeled on `stub_toutv.py`).
- `tests/test_api.py` — search maps hits; launch deep-links `/launch/837?...`.
- `frontend/src/lib/YouTube.test.ts` — search → results → tap → `tv.youtubeLaunch` called (modeled on `Lookup.test.ts`).

## Out of scope

- Paging YouTube results (#107).
- Matching YouTube videos to library films (manual "Match a film" already works once a film is in the library).
- One combined search for TMDB/TOU.TV/YouTube (#89).
- YouTube Music playlists / casting (#132, #133).
