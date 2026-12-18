import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from stub_justwatch import StubJustWatch
from stub_toutv import FILMS as TOUTV_FILMS, SERIES as TOUTV_SERIES, StubTouTv
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.importer import ExportNetworkError, slug_from_location
from tvhub.justwatch import JustWatchError, JustWatchMatch
from tvhub.letterboxd import Letterboxd, LbdMissing
from tvhub.models import SearchHit, StreamOffer, TouTvTitle
from tvhub.resolver import rule_for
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


def test_play_returns_before_prime_post_launch_finishes(tmp_path: Path) -> None:
    import socket
    import threading
    import time

    import httpx
    import uvicorn

    fake = FakeRoku()
    settle_started = threading.Event()
    release = threading.Event()
    settle_s = rule_for("prime").post_launch_settle_s

    def sleep(seconds: float) -> None:
        if seconds == settle_s:
            settle_started.set()
            release.wait(5)

    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(),
        lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleep,
    )
    hub.startup()
    fid = hub.film_detail(SLUG)["film"]["id"]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(hub), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.01)
        assert server.started
        r = httpx.post(
            f"http://127.0.0.1:{port}/api/films/{fid}/play",
            json={"service_id": "prime", "kind": "deep_link"}, timeout=1.5,
        )
        assert r.status_code == 200
        # The response arrives while the post-launch settle sleep is still blocking the background task.
        assert settle_started.wait(2)
        assert hub.session(r.json()["session_id"])["launch_check"] == "pending"
    finally:
        release.set()
        server.should_exit = True
        thread.join(5)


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
        "available": [],
        "seen": False, "rating": None, "liked": False,
    }]}
    assert jw.search_calls == ["charade"]


def test_search_marks_seen_films_with_rating_and_like(tmp_path: Path) -> None:
    from tvhub import db, library

    hits = [
        SearchHit("Charade", 1963, None, 4808, "tm28600"),  # diary film without tmdb_id: title/year match
        SearchHit("Tootsie", 1982, None, 10661, "tm10661"),  # matched by tmdb_id despite different title
        SearchHit("Heat", 1995, None, 949, "tm949"),  # seen_film only: seen, no rating
        SearchHit("Charade", 2002, None, 1, "tm1"),  # same title, other year: unseen
    ]
    client = make_client(tmp_path, runner, StubJustWatch(search_results=hits))
    conn = db.connect(tmp_path / "t.db")
    charade = library.ensure_film(conn, "charade", "CHARADE", 1963)
    tootsie = library.ensure_film(conn, "tootsie", "Tootsie (renamed)", 1982)
    conn.execute("UPDATE film SET tmdb_id = 10661 WHERE id = ?", (tootsie,))
    for film_id, date, rating, liked in [
        (charade, "2020-01-01", 3.0, 1),
        (charade, "2024-01-01", 4.5, 0),  # latest rating wins; like from any entry
        (tootsie, "2021-01-01", None, 0),
    ]:
        conn.execute(
            "INSERT INTO diary_entry (film_id, watched_date, rating, liked, origin, post_state)"
            " VALUES (?, ?, ?, ?, 'letterboxd', 'posted')",
            (film_id, date, rating, liked),
        )
    library.add_seen_film(conn, "heat", "Heat", 1995, "recommendation", "2026-01-01T00:00:00")
    conn.commit()
    conn.close()

    results = client.get("/api/search", params={"q": "x"}).json()["results"]
    assert [(h["seen"], h["rating"], h["liked"]) for h in results] == [
        (True, 4.5, True), (True, None, False), (True, None, False), (False, None, False),
    ]


def test_search_marks_subscribed_services_and_toutv_catalog_matches(tmp_path: Path) -> None:
    class SearchJustWatch(StubJustWatch):
        def search(self, query: str) -> list[tuple[SearchHit, tuple[StreamOffer, ...]]]:
            self.search_calls.append(query)
            return [
                (SearchHit("TOOTSIE", 1982, None, 10661, "tm10661"), (
                    StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
                    StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1"),
                )),
                (SearchHit("Charade", 1963, None, 4808, "tm28600"), (
                    StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/1"),
                )),
            ]

    fake = FakeRoku()
    # TOU.TV is first in services, but Tubi deep-links, so Tubi comes first.
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), SearchJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["toutv", "tubi"], toutv=StubTouTv())
    hub.startup()
    hub.refresh_toutv_titles()
    r = TestClient(create_app(hub)).get("/api/search", params={"q": "tootsie"})
    assert r.status_code == 200
    assert [hit["available"] for hit in r.json()["results"]] == [["Tubi", "ICI TOU.TV"], []]


def test_film_detail_offers_toutv_only_when_film_is_in_catalog(tmp_path: Path) -> None:
    in_catalog = TouTvTitle("film", "night-of-the-living-dead", "1", "Night of the Living Dead", "", "Member")

    def detail_plan_ids(name: str, stub: StubTouTv) -> list[str]:
        fake = FakeRoku()
        hub = Hub(tmp_path / name, Letterboxd(runner), StubJustWatch(),
                  lambda: Roku("x", transport=fake.transport), ["tubi", "toutv"], toutv=stub)
        hub.startup()
        r = TestClient(create_app(hub)).get("/api/films", params={"ref": SLUG})
        assert r.status_code == 200
        return [p["service_id"] for p in r.json()["plans"]]

    assert "toutv" in detail_plan_ids("t1.db", StubTouTv([in_catalog]))
    assert "toutv" not in detail_plan_ids("t2.db", StubTouTv())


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


def test_film_lookup_by_unknown_tmdb_maps_to_404(tmp_path: Path) -> None:
    def no_film(args: list[str]) -> str:
        if args[0] == "web":
            return '<meta property="og:url" content="https://letterboxd.com/tmdb/999/">'
        return ""

    client = make_client(tmp_path, no_film)
    r = client.get("/api/films", params={"ref": "tmdb:999"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def test_film_lookup_by_unknown_slug_maps_to_404(tmp_path: Path) -> None:
    def no_film(args: list[str]) -> str:
        if args[0] == "film":
            return "{}"  # lbd placeholder output for a missing slug: no uid
        return ""

    client = make_client(tmp_path, no_film)
    r = client.get("/api/films", params={"ref": "does-not-exist"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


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


def test_add_film_to_playlist(setup) -> None:
    client, _ = setup
    client.post("/api/import", files={"file": ("export.zip", export_zip(), "application/zip")})
    pid = client.get("/api/playlists").json()[0]["id"]
    fid = film_id(client)
    assert client.post(f"/api/playlists/{pid}/films", json={"film_id": fid}).json() == {"added": True}
    assert client.post(f"/api/playlists/{pid}/films", json={"film_id": fid}).json() == {"added": False}
    entries = client.get(f"/api/playlists/{pid}").json()["entries"]
    assert [e["letterboxd_slug"] for e in entries] == ["heat", SLUG]
    for path, body in ((f"/api/playlists/999/films", {"film_id": fid}), (f"/api/playlists/{pid}/films", {"film_id": 999})):
        r = client.post(path, json=body)
        assert (r.status_code, r.json()["error"]) == (404, "not_found")
    assert [e["letterboxd_slug"] for e in client.get(f"/api/playlists/{pid}").json()["entries"]] == ["heat", SLUG]


def test_unknown_playlist_is_404(setup) -> None:
    client, _ = setup
    r = client.get("/api/playlists/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def make_toutv_client(tmp_path: Path, stub: StubTouTv) -> tuple[TestClient, FakeRoku]:
    fake = FakeRoku()
    hub = Hub(
        tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
        ["tubi"], toutv=stub,
    )
    hub.startup()
    return TestClient(create_app(hub)), fake


def test_toutv_titles_fetch_once_then_serve_cache_by_kind(tmp_path: Path) -> None:
    stub = StubTouTv()
    client, _ = make_toutv_client(tmp_path, stub)
    films = [
        {"kind": "film", "slug": "calamity-une-enfance-de-martha-jane-cannary", "key": "2424973317",
         "title": "Calamity, une enfance de Martha Jane Cannary", "info": "Animation | 82 min", "tier": "Member"},
        {"kind": "film", "slug": "tootsie", "key": "2424982893", "title": "Tootsie",
         "info": "Drame | 117 min", "tier": "Premium"},
    ]
    series = [
        {"kind": "serie", "slug": "antigang", "key": "2424975838", "title": "Antigang",
         "info": "Crime et police | 2 saisons", "tier": "Member"},
    ]
    r = client.get("/api/toutv/titles")
    assert r.status_code == 200 and r.json() == films
    assert stub.calls == 1
    assert client.get("/api/toutv/titles", params={"kind": "film"}).json() == films
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).json() == series
    assert stub.calls == 1
    assert client.get("/api/toutv/titles", params={"kind": "bogus"}).status_code == 422


def test_toutv_refresh_replaces_cache_for_both_kinds(tmp_path: Path) -> None:
    stub = StubTouTv()
    client, _ = make_toutv_client(tmp_path, stub)
    assert client.get("/api/toutv/titles").status_code == 200
    stub.titles = [
        TouTvTitle("film", "docteur", "2424973160", "Docteur?", "Comédie et humour | 89 min", "Member"),
        TouTvTitle("serie", "les-invincibles", "2424900001", "Les Invincibles", "Comédie | 3 saisons", "Premium"),
    ]
    r = client.post("/api/toutv/refresh")
    assert r.status_code == 200
    assert r.json() == [
        {"kind": "film", "slug": "docteur", "key": "2424973160", "title": "Docteur?",
         "info": "Comédie et humour | 89 min", "tier": "Member"},
        {"kind": "serie", "slug": "les-invincibles", "key": "2424900001", "title": "Les Invincibles",
         "info": "Comédie | 3 saisons", "tier": "Premium"},
    ]
    assert stub.calls == 2
    assert client.get("/api/toutv/titles").json() == r.json()[:1]
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).json() == r.json()[1:]


def test_toutv_launch_sends_film_as_movie(tmp_path: Path) -> None:
    client, fake = make_toutv_client(tmp_path, StubTouTv())
    assert client.get("/api/toutv/titles").status_code == 200
    fake.calls.clear()
    r = client.post(f"/api/toutv/titles/film/{TOUTV_FILMS[0].slug}/launch")
    assert r.status_code == 200
    assert fake.calls == [
        ("POST", "/launch/634176?contentId=calamity-une-enfance-de-martha-jane-cannary&mediaType=movie"),
    ]


def test_toutv_launch_sends_series_as_series(tmp_path: Path) -> None:
    client, fake = make_toutv_client(tmp_path, StubTouTv())
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).status_code == 200
    fake.calls.clear()
    r = client.post(f"/api/toutv/titles/serie/{TOUTV_SERIES[0].slug}/launch")
    assert r.status_code == 200
    assert fake.calls == [
        ("POST", "/launch/634176?contentId=antigang&mediaType=series"),
    ]


def test_toutv_launch_unknown_slug_is_404(tmp_path: Path) -> None:
    client, fake = make_toutv_client(tmp_path, StubTouTv())
    assert client.get("/api/toutv/titles").status_code == 200
    fake.calls.clear()
    r = client.post("/api/toutv/titles/film/nope/launch")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    assert fake.calls == []


def test_toutv_launch_same_slug_dispatches_by_kind(tmp_path: Path) -> None:
    stub = StubTouTv([
        TouTvTitle("film", "shared", "1", "Shared", "Drame | 90 min", "Member"),
        TouTvTitle("serie", "shared", "2", "Shared", "Drame | 2 saisons", "Member"),
    ])
    client, fake = make_toutv_client(tmp_path, stub)
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).status_code == 200
    fake.calls.clear()
    assert client.post("/api/toutv/titles/film/shared/launch").status_code == 200
    assert client.post("/api/toutv/titles/serie/shared/launch").status_code == 200
    assert fake.calls == [
        ("POST", "/launch/634176?contentId=shared&mediaType=movie"),
        ("POST", "/launch/634176?contentId=shared&mediaType=series"),
    ]


def test_toutv_fetch_failure_maps_to_502_and_keeps_cache(tmp_path: Path) -> None:
    stub = StubTouTv()
    client, _ = make_toutv_client(tmp_path, stub)
    stub.fail = True
    r = client.get("/api/toutv/titles", params={"kind": "serie"})
    assert (r.status_code, r.json()["error"]) == (502, "toutv_error")
    stub.fail = False
    assert len(client.get("/api/toutv/titles").json()) == 2
    assert len(client.get("/api/toutv/titles", params={"kind": "serie"}).json()) == 1
    stub.fail = True
    r = client.post("/api/toutv/refresh")
    assert (r.status_code, r.json()["error"]) == (502, "toutv_error")
    assert len(client.get("/api/toutv/titles").json()) == 2
    assert len(client.get("/api/toutv/titles", params={"kind": "serie"}).json()) == 1


def test_remote_keypress(setup) -> None:
    client, fake = setup
    for key, path in [("Select", "Select"), ("Lit_a", "Lit_a"), ("Lit_%2F", "Lit_/"), ("Lit_%20", "Lit_ ")]:
        assert client.post(f"/api/remote/key/{key}").status_code == 200
        assert fake.calls[-1] == ("POST", f"/keypress/{path}")
    calls = len(fake.calls)
    for bad in ["Reboot", "Lit_ab", "Lit_"]:
        r = client.post(f"/api/remote/key/{bad}")
        assert (r.status_code, r.json()["error"]) == (400, "bad_request")
    assert len(fake.calls) == calls
    fake.forbid_control = True
    r = client.post("/api/remote/key/Home")
    assert (r.status_code, r.json()["error"]) == (503, "tv_control_disabled")


def test_remote_apps_subscribed_first(setup) -> None:
    client, fake = setup
    fake.apps = [("13", "Prime Video"), ("99999", "Crave"), ("41468", "Tubi - Free Movies & TV")]
    apps = client.get("/api/remote/apps").json()
    assert [(a["id"], a["subscribed"]) for a in apps] == [("41468", True), ("13", False), ("99999", False)]


def test_remote_app_icon_and_launch(setup) -> None:
    client, fake = setup
    r = client.get("/api/remote/apps/13/icon")
    assert (r.status_code, r.headers["content-type"], r.content) == (200, "image/png", b"\x89PNG")
    assert client.get("/api/remote/apps/nope/icon").status_code == 502
    assert client.post("/api/remote/apps/13/launch").status_code == 200
    assert fake.active == ("13", "Prime Video")


def test_now_playing(setup) -> None:
    client, fake = setup
    assert client.get("/api/now-playing").json() == {
        "app": None, "state": "close", "position_s": None, "duration_s": None, "film": None,
    }
    session_id = client.post(
        f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}
    ).json()["session_id"]
    fake.state, fake.position_ms, fake.duration_ms = "play", 61_000, 6_799_000
    body = client.get("/api/now-playing").json()
    assert body["app"] == {"id": "41468", "name": "Tubi - Free Movies & TV"}
    assert (body["state"], body["position_s"], body["duration_s"]) == ("play", 61, 6799)
    assert body["film"]["session_id"] == session_id
    assert body["film"]["title"] == "Night of the Living Dead"
    fake.active = ("13", "Prime Video")  # another app: the session no longer describes the screen
    assert client.get("/api/now-playing").json()["film"] is None


def test_db_unreachable_is_503(setup, monkeypatch) -> None:
    from tvhub.errors import DbUnreachable

    client, _ = setup

    def down() -> list[dict]:
        raise DbUnreachable("turso down")

    monkeypatch.setattr(Hub, "playlists", lambda self: down())
    resp = client.get("/api/playlists")
    assert resp.status_code == 503
    assert resp.json() == {"error": "db_unreachable", "detail": "turso down"}
