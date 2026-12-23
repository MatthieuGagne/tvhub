from pathlib import Path

from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from stub_youtube import StubYouTube
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.letterboxd import Letterboxd
from tvhub.models import YouTubeVideo
from tvhub.roku import Roku


def runner(args: list[str]) -> str:
    return ""


def make_client(tmp_path: Path, stub: StubYouTube) -> tuple[TestClient, FakeRoku]:
    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], youtube=stub,
    )
    hub.startup()
    return TestClient(create_app(hub)), fake


def test_youtube_search_maps_hits(tmp_path: Path) -> None:
    stub = StubYouTube([YouTubeVideo("dQw4w9WgXcQ", "Rick Astley", "RickAstleyVEVO", "https://i.ytimg.com/vi/x/mqdefault.jpg")])
    client, _ = make_client(tmp_path, stub)
    r = client.get("/api/youtube/search", params={"q": "rick"})
    assert r.status_code == 200
    assert r.json() == {"results": [
        {"video_id": "dQw4w9WgXcQ", "title": "Rick Astley", "channel": "RickAstleyVEVO",
         "thumbnail_url": "https://i.ytimg.com/vi/x/mqdefault.jpg"},
    ]}
    assert stub.calls == 1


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
    assert fake.calls == [("POST", "/launch/837?contentId=dQw4w9WgXcQ&mediaType=movie")]
