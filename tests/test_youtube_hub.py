from pathlib import Path

from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_youtube import StubYouTube
from api_client import make_api_client
from tvhub.api import create_app
from tvhub.letterboxd import Letterboxd
from tvhub.models import YouTubeVideo
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
)
from tvhub.resolver import rule_for
from tvhub.roku import Roku


def runner(args: list[str]) -> str:
    return ""


def make_client(tmp_path: Path, stub: StubYouTube) -> tuple[TestClient, FakeRoku]:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), youtube=stub, sleep=lambda s: None,
    )
    hub.startup()
    return make_api_client(hub), fake


def test_youtube_search_maps_hits(tmp_path: Path) -> None:
    stub = StubYouTube([YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/x/mqdefault.jpg")])
    client, _ = make_client(tmp_path, stub)
    r = client.get("/api/youtube/search", params={"q": "rick"})
    assert r.status_code == 200
    assert r.json() == {"items": [
        {"video_id": "dQw4w9WgXcQ", "title": "Rick Astley", "channel": "RickAstleyVEVO",
         "thumbnail_url": "https://i.ytimg.com/vi/x/mqdefault.jpg"},
    ], "has_more": False, "next": None, "total": None}
    assert stub.calls == 1


def test_youtube_search_pages_via_cursor(tmp_path: Path) -> None:
    stub = StubYouTube([YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "")], next_page_token="PAGE_2")
    client, _ = make_client(tmp_path, stub)
    r = client.get("/api/youtube/search", params={"q": "rick"})
    body = r.json()
    assert body == {"items": [{"video_id": "dQw4w9WgXcQ", "title": "Rick Astley",
                                "channel": "RickAstleyVEVO", "thumbnail_url": ""}],
                    "has_more": True, "next": "PAGE_2", "total": None}
    stub.next_page_token = None  # simulate end of results on the second page
    r2 = client.get("/api/youtube/search", params={"q": "rick", "cursor": "PAGE_2"})
    assert r2.json() == {"items": [{"video_id": "dQw4w9WgXcQ", "title": "Rick Astley",
                                    "channel": "RickAstleyVEVO", "thumbnail_url": ""}],
                         "has_more": False, "next": None, "total": None}
    assert stub.page_tokens == [None, "PAGE_2"]


def test_youtube_search_empty_query_is_400(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, StubYouTube())
    assert client.get("/api/youtube/search", params={"q": "  "}).status_code == 400


def test_youtube_search_failure_is_502(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path, StubYouTube(fail=True))
    r = client.get("/api/youtube/search", params={"q": "x"})
    assert (r.status_code, r.json()["error"]) == (502, "youtube_error")


def test_youtube_launch_deep_links_837_as_movie(tmp_path: Path) -> None:
    client, fake = make_client(tmp_path, StubYouTube())
    fake.calls.clear()
    r = client.post("/api/youtube/videos/dQw4w9WgXcQ/launch")
    assert r.status_code == 200
    body = r.json()
    assert body["session_id"] is None
    assert body["action"] is None
    assert body["plan"]["content_id"] == "dQw4w9WgXcQ"
    posts = [c for c in fake.calls if c[0] == "POST"]
    assert posts[0] == ("POST", "/launch/837?contentId=dQw4w9WgXcQ&mediaType=movie")
    assert posts[1:] == [("POST", "/keypress/Select")] * rule_for("youtube").post_launch_attempts


def test_youtube_launch_remote_carries_post_launch_action(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), youtube=StubYouTube(), sleep=lambda s: None,
        roku_mode="remote",
    )
    hub.startup()
    client = make_api_client(hub)
    r = client.post("/api/youtube/videos/dQw4w9WgXcQ/launch")
    assert r.status_code == 200
    assert r.json()["session_id"] is None
    rule = rule_for("youtube")
    action = r.json()["action"]
    assert action["channel_id"] == "837"
    assert action["params"] == {"contentId": "dQw4w9WgXcQ", "mediaType": "movie"}
    assert action["verify_delay_s"] is None
    assert action["channel_timeout_s"] == POST_LAUNCH_CHANNEL_TIMEOUT_S
    assert action["channel_poll_s"] == POST_LAUNCH_POLL_INTERVAL_S
    assert action["player_poll_s"] == POST_LAUNCH_PLAYER_POLL_S
    assert action["post_launch"] == {
        "key": rule.post_launch_key,
        "settle_s": rule.post_launch_settle_s,
        "attempts": rule.post_launch_attempts,
        "retry_s": rule.post_launch_retry_s,
    }
    assert fake.calls == []
