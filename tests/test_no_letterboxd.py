from pathlib import Path

from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from api_client import make_api_client
from tvhub.api import create_app
from tvhub.letterboxd import LbdMissing, Letterboxd
from tvhub.models import SearchHit
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails


def missing(args: list[str]) -> str:
    raise LbdMissing(" ".join(args), "lbd not installed")


def test_whole_app_without_letterboxd(tmp_path: Path) -> None:
    hit = SearchHit("Charade", 1963, None, 4808, "tm28600")
    tmdb = StubTmdb()
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(missing),
        justwatch=StubJustWatch(search_results=[hit]), roku=lambda: Roku("x", transport=fake.transport),
        sleep=lambda s: None, tmdb=tmdb,
    )
    hub.startup()
    client = make_api_client(hub)
    result = client.get("/api/search", params={"q": "charade"}).json()["items"][0]
    tmdb.movies[result["tmdb_id"]] = TmdbDetails(
        result["tmdb_id"], result["title"], result["year"], 90, "Someone", None
    )
    film = client.get("/api/films", params={"ref": f"tmdb:{result['tmdb_id']}"}).json()["film"]
    assert client.get(f"/api/films/{film['id']}").status_code == 200
    plan = client.get(f"/api/films/{film['id']}").json()["plans"][0]
    fake.state = "play"
    session = client.post(
        f"/api/films/{film['id']}/play", json={"service_id": plan["service_id"], "kind": plan["kind"]}
    ).json()
    logged = client.post(
        f"/api/films/{film['id']}/log",
        json={"watched_date": "2026-12-21", "rating": 4, "session_id": session["session_id"]},
    ).json()
    assert logged["lb_sync_state"] == "pending"
    assert [e["title"] for e in client.get("/api/diary").json()["items"]] == [result["title"]]
    assert client.get("/api/letterboxd/status").json()["counts"]["pending"] == 1
