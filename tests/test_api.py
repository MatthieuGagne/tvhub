import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.importer import ExportNetworkError, slug_from_location
from tvhub.justwatch import JustWatchError, JustWatchMatch
from tvhub.letterboxd import Letterboxd, LbdMissing
from tvhub.models import SearchHit
from tvhub.roku import Roku

FIXTURES = Path(__file__).parent / "fixtures"
SLUG = "night-of-the-living-dead"


def runner(args: list[str]) -> str:
    if args[0] == "film":
        return (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")
    if args[0] == "web":
        return '<body data-tmdb-id="10331">'
    return ""


EXPORT_LOCATIONS = {
    "https://boxd.it/w1": "https://letterboxd.com/film/heat/",
    "https://boxd.it/d1": "https://letterboxd.com/matthieug/film/glass-2019/",
    "https://boxd.it/w2": "https://letterboxd.com/film/casablanca/",
}


def export_resolver(uri: str) -> str:
    return slug_from_location(EXPORT_LOCATIONS[uri]) or ""


def export_zip() -> bytes:
    files = {
        "profile.csv": "Date Joined,Username\n2019-06-03,MatthieuG\n",
        "watchlist.csv": "Date,Name,Year,Letterboxd URI\n2026-01-01,Heat,1995,https://boxd.it/w1\n",
        "diary.csv": "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n"
        "2019-06-03,Glass,2019,https://boxd.it/d1,4,,,2019-05-23\n",
        "watched.csv": "Date,Name,Year,Letterboxd URI\n2019-06-04,Casablanca,1942,https://boxd.it/w2\n",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return buf.getvalue()


@pytest.fixture
def setup(tmp_path: Path):
    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], sleep=lambda s: None, slug_resolver=export_resolver,
    )
    hub.startup()
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "index.html").write_text("<h1>tvhub</h1>", encoding="utf-8")
    return TestClient(create_app(hub, tmp_path / "ui")), fake


def film_id(client: TestClient) -> int:
    return client.get("/api/films", params={"ref": SLUG}).json()["film"]["id"]


def test_health(setup) -> None:
    client, fake = setup
    assert client.get("/api/health").json() == {"tv": "connected"}
    fake.down = True
    assert client.get("/api/health").json() == {"tv": "unreachable"}


def test_film_lookup_and_bad_ref(setup) -> None:
    client, _ = setup
    body = client.get("/api/films", params={"ref": SLUG}).json()
    assert body["plans"][0]["service_id"] == "tubi"
    r = client.get("/api/films", params={"ref": "The Thing"})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_play_runs_verification_then_log(setup) -> None:
    client, fake = setup
    fid = film_id(client)
    fake.state = "play"
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"})
    assert r.status_code == 200
    session_id = r.json()["session_id"]
    assert client.get(f"/api/sessions/{session_id}").json()["launch_check"] == "ok"
    assert client.get("/api/prompt").json()["id"] == session_id
    r = client.post(
        f"/api/sessions/{session_id}/log",
        json={"watched_date": "2026-12-16", "rating": 4.5, "review": "Great", "liked": True, "rewatch": False, "tags": ["horror"]},
    )
    assert r.json()["post_state"] == "posted"
    assert client.get("/api/prompt").json() is None


def test_close(setup) -> None:
    client, _ = setup
    session_id = client.post(f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}).json()["session_id"]
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert r.json()["status"] == "unfinished"
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")


def test_error_mapping(setup) -> None:
    client, fake = setup
    fid = film_id(client)
    r = client.get("/api/sessions/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "netflix", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")
    fake.forbid_control = True
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (503, "tv_control_disabled")
    fake.forbid_control = False
    fake.down = True
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "open"})
    assert (r.status_code, r.json()["error"]) == (503, "tv_unreachable")


def test_rating_validation(setup) -> None:
    client, _ = setup
    r = client.post("/api/sessions/1/log", json={"watched_date": "2026-12-16", "rating": 4.3})
    assert r.status_code == 422


def test_letterboxd_missing_maps_to_503(tmp_path: Path) -> None:
    def missing(args: list[str]) -> str:
        raise LbdMissing(args[0], "'lbd' not found on PATH")

    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(missing), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"])
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "the-thing"})
    assert (r.status_code, r.json()["error"]) == (503, "letterboxd_unavailable")


def test_justwatch_failure_maps_to_502(tmp_path: Path) -> None:
    class DownJustWatch(StubJustWatch):
        def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> JustWatchMatch | None:
            raise JustWatchError("JustWatch unreachable: no route")

    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), DownJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"])
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": SLUG})
    assert (r.status_code, r.json()["error"]) == (502, "justwatch_error")


def make_client(tmp_path: Path, runner, jw: StubJustWatch | None = None) -> TestClient:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), jw or StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi"])
    hub.startup()
    return TestClient(create_app(hub))


def test_search_returns_results(tmp_path: Path) -> None:
    hit = SearchHit("Charade", 1963, "https://images.justwatch.com/poster/1/s332/charade.jpg", 4808, "tm28600")
    jw = StubJustWatch(search_results=[hit])
    client = make_client(tmp_path, runner, jw)
    r = client.get("/api/search", params={"q": " charade "})
    assert r.status_code == 200
    assert r.json() == {"results": [{
        "title": "Charade", "year": 1963,
        "poster_url": "https://images.justwatch.com/poster/1/s332/charade.jpg",
        "tmdb_id": 4808, "justwatch_id": "tm28600",
    }]}
    assert jw.search_calls == ["charade"]


def test_search_empty_query_is_bad_request(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    for params in ({"q": ""}, {"q": "   "}, {}):
        r = client.get("/api/search", params=params)
        assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_search_justwatch_failure_maps_to_502(tmp_path: Path) -> None:
    class DownJustWatch(StubJustWatch):
        def search(self, query: str) -> list[SearchHit]:
            raise JustWatchError("JustWatch unreachable: no route")

    client = make_client(tmp_path, runner, DownJustWatch())
    r = client.get("/api/search", params={"q": "charade"})
    assert (r.status_code, r.json()["error"]) == (502, "justwatch_error")


def test_film_lookup_by_tmdb_ref(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def tmdb_runner(args: list[str]) -> str:
        calls.append(args)
        if args[0] == "film":
            return json.dumps({
                "name": "Charade", "year": 1963, "slug": "charade", "uid": "film:1",
                "directors": ["Stanley Donen"], "poster_urls": {}, "raw_json": {"runTime": 113},
            })
        if args[0] == "web":
            if args[2].startswith("/tmdb/"):
                return (FIXTURES / "lb_tmdb_4808.html").read_text(encoding="utf-8")
            return '<body data-tmdb-id="4808">'
        return ""

    client = make_client(tmp_path, tmdb_runner)
    r = client.get("/api/films", params={"ref": "tmdb:4808"})
    assert r.status_code == 200
    body = r.json()
    assert body["film"]["letterboxd_slug"] == "charade"
    assert body["film"]["title"] == "Charade"
    assert ["web", "get", "/tmdb/4808/", "--format", "raw"] in calls
    assert ["film", "charade", "--format", "json"] in calls


def test_film_lookup_by_unknown_tmdb_maps_to_502(tmp_path: Path) -> None:
    def no_film(args: list[str]) -> str:
        if args[0] == "web":
            return '<meta property="og:url" content="https://letterboxd.com/tmdb/999/">'
        return ""

    client = make_client(tmp_path, no_film)
    r = client.get("/api/films", params={"ref": "tmdb:999"})
    assert (r.status_code, r.json()["error"]) == (502, "letterboxd_error")


def test_serves_ui(setup) -> None:
    client, _ = setup
    assert "tvhub" in client.get("/").text


def test_import_export_flow(setup) -> None:
    client, _ = setup
    assert client.get("/api/import/status").json() == {"imported": False, "imported_at": None}
    r = client.post("/api/import", files={"file": ("export.zip", export_zip(), "application/zip")})
    assert r.status_code == 200
    body = r.json()
    assert body["playlist_count"] == 1 and body["film_count"] == 3 and body["diary_count"] == 2
    assert client.get("/api/import/status").json()["imported"] is True
    playlists = client.get("/api/playlists").json()
    assert [(p["name"], p["film_count"]) for p in playlists] == [("Watchlist", 1)]
    detail = client.get(f"/api/playlists/{playlists[0]['id']}").json()
    assert [e["letterboxd_slug"] for e in detail["entries"]] == ["heat"]
    diary = client.get("/api/diary").json()
    assert [(d["letterboxd_slug"], d["watched_date"], d["rating"]) for d in diary] == [
        ("casablanca", "2019-06-04", None),
        ("glass-2019", "2019-05-23", 4.0),
    ]
    r = client.post("/api/import", files={"file": ("export.zip", export_zip(), "application/zip")})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")


def test_import_bad_zip_leaves_status_unimported(setup) -> None:
    client, _ = setup
    r = client.post("/api/import", files={"file": ("bad.zip", b"not a zip", "application/zip")})
    assert r.status_code == 400
    assert client.get("/api/import/status").json()["imported"] is False


def test_import_network_failure_leaves_status_unimported(tmp_path: Path) -> None:
    def down(uri: str) -> str:
        raise ExportNetworkError(f"could not resolve {uri}")

    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], slug_resolver=down,
    )
    hub.startup()
    client = TestClient(create_app(hub))
    r = client.post("/api/import", files={"file": ("export.zip", export_zip(), "application/zip")})
    assert (r.status_code, r.json()["error"]) == (502, "letterboxd_error")
    assert client.get("/api/import/status").json()["imported"] is False


def test_unknown_playlist_is_404(setup) -> None:
    client, _ = setup
    r = client.get("/api/playlists/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
