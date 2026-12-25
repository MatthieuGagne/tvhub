import httpx
import pytest

from tvhub.models import YouTubeVideo
from tvhub.youtube import YOUTUBE_MAX_RESULTS, YOUTUBE_SEARCH_URL, YouTube, YouTubeError


def video(video_id: str, title: str, channel: str, thumb: str = "") -> dict:
    return {
        "id": {"kind": "youtube#video", "videoId": video_id},
        "snippet": {"title": title, "channelTitle": channel, "thumbnails": {"medium": {"url": thumb}}},
    }


def make(key: str = "k", handler=None) -> YouTube:
    return YouTube(key, transport=httpx.MockTransport(handler))


def test_search_parses_results_and_sends_query() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": [video("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg")]})

    hits = make(handler=handle).search("rick astley")
    assert hits == [YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/dQw4w9WgXcQ/mqdefault.jpg")]
    url = seen["url"]
    assert url.startswith(YOUTUBE_SEARCH_URL)
    assert "q=rick+astley" in url
    assert f"maxResults={YOUTUBE_MAX_RESULTS}" in url
    assert "type=video" in url


def test_movie_search_sends_video_type_and_unescapes_titles() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": [video("v1", "Can&#39;t Be Stopped", "YouTube Movies")]})

    videos, _ = make(handler=handle).search_paged("x", video_type="movie")
    assert "videoType=movie" in seen["url"]
    assert videos[0].title == "Can't Be Stopped"


def test_search_sends_region_code() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": []})

    make(handler=handle).search("x")  # default region
    assert "regionCode=CA" in seen["url"]

    YouTube("k", transport=httpx.MockTransport(handle), region_code="US").search("x")
    assert "regionCode=US" in seen["url"]


def test_search_sends_relevance_language_only_when_set() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"items": []})

    make(handler=handle).search("x")
    assert "relevanceLanguage" not in seen["url"]

    YouTube("k", transport=httpx.MockTransport(handle), relevance_language="fr").search("x")
    assert "relevanceLanguage=fr" in seen["url"]


def test_missing_key_raises() -> None:
    with pytest.raises(YouTubeError, match="YOUTUBE_API_KEY"):
        YouTube(None).search("anything")


def test_http_error_raises_with_reason() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": {"message": "The API key is invalid"}})

    with pytest.raises(YouTubeError, match="403.*API key"):
        make(handler=handle).search("x")


def test_invalid_json_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="not json")

    with pytest.raises(YouTubeError, match="invalid JSON"):
        make(handler=handle).search("x")


def test_malformed_shape_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"kind": "youtube#searchListResponse"})

    with pytest.raises(YouTubeError, match="items is not a list"):
        make(handler=handle).search("x")


def test_malformed_entry_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [{"id": {"kind": "youtube#video"}}]})

    with pytest.raises(YouTubeError, match="malformed"):
        make(handler=handle).search("x")


def test_unreachable_raises() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    with pytest.raises(YouTubeError, match="unreachable"):
        make(handler=handle).search("x")


def test_missing_thumbnail_is_empty_string() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [video("abc", "T", "C")]})

    assert make(handler=handle).search("x") == [YouTubeVideo("abc", "T", "C", "")]


def test_search_paged_sends_page_token_and_returns_next() -> None:
    seen: dict = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        return httpx.Response(200, json={
            "items": [video("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO")],
            "nextPageToken": "NEXT_PAGE_TOKEN",
        })

    videos, next_token = make(handler=handle).search_paged("rick", page_token="PAGE_1", max_results=5)
    assert videos == [YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "")]
    assert next_token == "NEXT_PAGE_TOKEN"
    assert "pageToken=PAGE_1" in seen["url"]
    assert "maxResults=5" in seen["url"]


def test_search_paged_end_of_results() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"items": [video("a", "T", "C")]})

    videos, next_token = make(handler=handle).search_paged("x")
    assert videos == [YouTubeVideo("a", "T", "C", "")]
    assert next_token is None
