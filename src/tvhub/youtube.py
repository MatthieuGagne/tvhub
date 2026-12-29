"""Search YouTube from the Data API v3 so the phone types instead of the Roku remote."""

import html
from collections.abc import Sequence

import httpx

from .models import YouTubeVideo
from .text import plain
from .tls import client_verify

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_TIMEOUT_S = 10.0
YOUTUBE_MAX_RESULTS = 20
# YouTube's own store channel: its films are the paid rent/buy ones (JustWatch CA never lists them).
YOUTUBE_MOVIES_CHANNEL = "YouTube Movies"


class YouTubeError(Exception):
    pass


def store_video_id(videos: Sequence[YouTubeVideo], title: str) -> str | None:
    """The first exact-title video from YouTube's store channel, else None (fan uploads and near-titles never count)."""
    wanted = plain(title)
    return next(
        (v.video_id for v in videos if v.channel == YOUTUBE_MOVIES_CHANNEL and plain(v.title) == wanted),
        None,
    )


class YouTube:
    def __init__(
        self,
        api_key: str | None,
        transport: httpx.BaseTransport | None = None,
        region_code: str = "CA",
        relevance_language: str | None = None,
    ) -> None:
        self._api_key = api_key
        self._transport = transport
        self._region_code = region_code
        self._relevance_language = relevance_language

    def search(self, query: str) -> list[YouTubeVideo]:
        videos, _ = self.search_paged(query)
        return videos

    def search_paged(
        self,
        query: str,
        page_token: str | None = None,
        max_results: int = YOUTUBE_MAX_RESULTS,
        video_type: str | None = None,
    ) -> tuple[list[YouTubeVideo], str | None]:
        if not self._api_key:
            raise YouTubeError("YOUTUBE_API_KEY is not set")
        params = {
            "part": "snippet",
            "type": "video",
            "q": query,
            "maxResults": str(max_results),
            "key": self._api_key,
        }
        if self._region_code:
            params["regionCode"] = self._region_code
        if self._relevance_language:
            params["relevanceLanguage"] = self._relevance_language
        if page_token:
            params["pageToken"] = page_token
        if video_type:
            params["videoType"] = video_type
        with httpx.Client(
            timeout=YOUTUBE_TIMEOUT_S, transport=self._transport, verify=client_verify(self._transport),
        ) as client:
            try:
                resp = client.get(YOUTUBE_SEARCH_URL, params=params)
            except httpx.TransportError as e:
                raise YouTubeError(f"YouTube unreachable: {e}") from e
        if resp.status_code != 200:
            raise YouTubeError(f"YouTube HTTP {resp.status_code}{_error_reason(resp)}")
        try:
            body = resp.json()
        except ValueError as e:
            raise YouTubeError(f"YouTube returned invalid JSON: {e}") from e
        items = body.get("items")
        if not isinstance(items, list):
            raise YouTubeError("YouTube search data is malformed: items is not a list")
        return [_parse(item) for item in items], body.get("nextPageToken")


def _error_reason(resp: httpx.Response) -> str:
    try:
        message = resp.json().get("error", {}).get("message")
    except ValueError:
        return ""
    return f": {message}" if message else ""


def _parse(item: dict) -> YouTubeVideo:
    try:
        video_id = str(item["id"]["videoId"])
        snippet = item["snippet"]
        # The API HTML-escapes text fields ("Can&#39;t Be Stopped").
        title = html.unescape(str(snippet["title"]))
        channel = html.unescape(str(snippet["channelTitle"]))
        thumbs = snippet.get("thumbnails") or {}
        thumb = str((thumbs.get("medium") or {}).get("url") or "")
    except (KeyError, TypeError) as e:
        raise YouTubeError(f"YouTube search entry is malformed: {e}") from e
    return YouTubeVideo(video_id=video_id, title=title, channel=channel, thumbnail_url=thumb)
