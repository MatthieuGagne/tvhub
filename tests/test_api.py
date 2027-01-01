from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from stub_toutv import FILMS as TOUTV_FILMS, SERIES as TOUTV_SERIES, StubTouTv
from tvhub import db, diary_entry, identity, library, offers, play_session
from tvhub.api import FeedbackBody, LogBody, create_app
from tvhub.core import Hub
from tvhub.justwatch import JustWatchError, JustWatchMatch
from tvhub.letterboxd import Letterboxd, LbdMissing
from tvhub.models import LogRequest, SearchHit, StreamOffer, TouTvTitle
from tvhub.playback import FilmTarget
from tvhub.resolver import rule_for
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails, TmdbMovie

FIXTURES = Path(__file__).parent / "fixtures"
SLUG = "night-of-the-living-dead"
NOW = "2026-12-20T00:00:00+00:00"


def seed_slug(hub: Hub) -> int:
    with hub.database.connect() as conn:
        return identity.find_or_create(
            conn, title="Night of the Living Dead", year=1968, tmdb_id=10331, letterboxd_slug=SLUG,
        )


def runner(args: list[str]) -> str:
    if args[0] == "film":
        return (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")
    if args[0] == "whoami":
        return '{"username": "tester"}'
    if args[0] == "web":
        return '<body data-tmdb-id="10331">'
    return ""


@pytest.fixture
def setup(tmp_path: Path):
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
        mac_file=tmp_path / "tvhub.tv-mac",
    )
    hub.startup()
    seed_slug(hub)
    (tmp_path / "ui").mkdir()
    (tmp_path / "ui" / "index.html").write_text("<h1>tvhub</h1>", encoding="utf-8")
    return TestClient(create_app(hub, tmp_path / "ui")), fake


def film_id(client: TestClient) -> int:
    return client.get("/api/films", params={"ref": "tmdb:10331"}).json()["film"]["id"]


def test_health(setup) -> None:
    client, fake = setup
    assert client.get("/api/health").json() == {"tv": "connected", "wakeable": True, "waking": False, "wake_error": None}
    fake.down = True
    assert client.get("/api/health").json() == {"tv": "unreachable", "wakeable": False, "waking": False, "wake_error": None}


def test_film_lookup_and_bad_ref(setup) -> None:
    client, _ = setup
    body = client.get("/api/films", params={"ref": "tmdb:10331"}).json()
    assert body["plans"][0]["service_id"] == "tubi"
    r = client.get("/api/films", params={"ref": "The Thing"})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_open_film_by_id(setup) -> None:
    client, _ = setup
    fid = film_id(client)
    body = client.get(f"/api/films/{fid}").json()
    assert body["film"]["id"] == fid
    r = client.get("/api/films/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def test_play_runs_verification_then_log(setup) -> None:
    client, fake = setup
    fid = film_id(client)
    fake.state = "play"
    r = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"})
    assert r.status_code == 200
    assert set(r.json()) == {"plan", "session_id", "action"}
    assert r.json()["action"] is None
    session_id = r.json()["session_id"]
    assert client.get(f"/api/sessions/{session_id}").json()["launch_check"] == "ok"
    assert client.get("/api/sessions/current").json()["open"]["id"] == session_id
    r = client.post(
        f"/api/films/{fid}/log",
        json={
            "watched_date": "2026-12-16", "rating": 4.5, "review": "Great", "liked": True, "rewatch": False,
            "tags": ["horror"], "session_id": session_id,
        },
    )
    assert r.json()["lb_sync_state"] == "pending"
    assert client.get("/api/sessions/current").json()["open"] is None
    assert client.get("/api/prompt").status_code == 404


def test_close(setup) -> None:
    client, _ = setup
    session_id = client.post(f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}).json()["session_id"]
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert r.json()["status"] == "unfinished"
    r = client.post(f"/api/sessions/{session_id}/close", json={"status": "unfinished"})
    assert (r.status_code, r.json()["error"]) == (409, "conflict")


def test_current_sessions_endpoint(setup) -> None:
    client, _ = setup
    assert client.get("/api/sessions/current").json() == {"open": None, "continue_watching": []}
    session_id = client.post(
        f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"}
    ).json()["session_id"]
    body = client.get("/api/sessions/current").json()
    assert (body["open"]["id"], body["open"]["channel_id"]) == (session_id, "41468")


def test_attach_and_progress_endpoints(setup) -> None:
    client, _ = setup
    fid = film_id(client)
    r = client.post("/api/sessions/attach", json={"film_id": fid, "channel_id": "41468"})
    assert (r.status_code, r.json()["service_id"]) == (200, "tubi")
    session_id = r.json()["id"]
    r = client.post(f"/api/sessions/{session_id}/progress", json={"position_s": 61, "duration_s": 6799})
    assert (r.json()["last_position_s"], r.json()["duration_s"]) == (61, 6799)
    r = client.post("/api/sessions/attach", json={"film_id": fid, "channel_id": "13"})
    assert (r.status_code, r.json()["service_id"]) == (200, "prime")
    r = client.post("/api/sessions/attach", json={"film_id": fid, "channel_id": "999999"})
    assert (r.status_code, r.json()["service_id"], r.json()["channel_id"]) == (200, None, "999999")
    r = client.post("/api/sessions/attach", json={"film_id": 999, "channel_id": "41468"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def test_offers_refresh_starts_and_reports_running(tmp_path: Path) -> None:
    hub = build_hub(tmp_path / "t.db", justwatch=StubJustWatch())
    hub.startup()
    client = TestClient(create_app(hub))
    assert client.post("/api/offers/refresh").json() == {"status": "started"}
    hub.start_offer_refresh()
    assert client.post("/api/offers/refresh").json() == {"status": "running"}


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

    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleep,
    )
    hub.startup()
    seed_slug(hub)
    fid = hub.film_detail("tmdb:10331").film.id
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
        assert hub.session(r.json()["session_id"]).launch_check == "pending"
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
    r = client.post("/api/films/1/log", json={"watched_date": "2026-12-16", "rating": 4.3})
    assert r.status_code == 422


def test_log_repeat_idempotency_key_logs_once(setup) -> None:
    client, _ = setup
    fid = film_id(client)
    body = {"watched_date": "2026-12-16", "rating": 4.0}
    headers = {"Idempotency-Key": "a1"}
    first = client.post(f"/api/films/{fid}/log", json=body, headers=headers)
    again = client.post(f"/api/films/{fid}/log", json=body, headers=headers)
    assert (first.status_code, again.status_code) == (200, 200)
    assert again.json() == first.json()
    assert len(client.get("/api/diary").json()["items"]) == 1


def test_justwatch_failure_maps_to_502(tmp_path: Path) -> None:
    class DownJustWatch(StubJustWatch):
        def find_id(self, title: str, year: int | None, tmdb_id: int | None) -> JustWatchMatch | None:
            raise JustWatchError("JustWatch unreachable: no route")

    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=DownJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport),
    )
    hub.startup()
    seed_slug(hub)
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:10331"})
    assert (r.status_code, r.json()["error"]) == (502, "justwatch_error")


def make_client(tmp_path: Path, runner, jw: StubJustWatch | None = None) -> TestClient:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner),
        justwatch=jw or StubJustWatch(), roku=lambda: Roku("x", transport=fake.transport),
    )
    hub.startup()
    return TestClient(create_app(hub))


def test_search_returns_results(tmp_path: Path) -> None:
    hit = SearchHit("Charade", 1963, "https://images.justwatch.com/poster/1/s332/charade.jpg", 4808, "tm28600")
    jw = StubJustWatch(search_results=[hit])
    client = make_client(tmp_path, runner, jw)
    r = client.get("/api/search", params={"q": " charade "})
    assert r.status_code == 200
    assert r.json() == {"items": [{
        "title": "Charade", "year": 1963,
        "poster_url": "https://images.justwatch.com/poster/1/s332/charade.jpg",
        "tmdb_id": 4808, "justwatch_id": "tm28600",
        "available": [],
        "seen": False, "rating": None, "liked": False,
    }], "has_more": False, "next": None, "total": None}
    assert jw.search_calls == ["charade"]


def test_search_pages_via_cursor(tmp_path: Path) -> None:
    hits = [SearchHit(f"Night {n}", 1982, None, 1000 + n, f"tm{n}") for n in range(10)]
    page2 = SearchHit("Night 10", 1982, None, 1010, "tm10")

    class PagedJustWatch(StubJustWatch):
        def __init__(self) -> None:
            super().__init__(search_results=hits)
            self.paged_calls: list[tuple[str, int, str | None]] = []

        def search_paged(
            self, query: str, first: int = 30, after: str | None = None
        ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
            self.paged_calls.append((query, first, after))
            if after is None:
                return [(hit, ()) for hit in hits], True, "CURSOR_1"
            return [(page2, ())], False, None

    jw = PagedJustWatch()
    client = make_client(tmp_path, runner, jw)
    r = client.get("/api/search", params={"q": "night", "limit": 10})
    body = r.json()
    assert len(body["items"]) == 10
    assert body["has_more"] is True
    assert body["next"] == "CURSOR_1"
    assert body["total"] is None
    assert jw.paged_calls == [("night", 10, None)]
    r2 = client.get("/api/search", params={"q": "night", "cursor": body["next"]})
    body2 = r2.json()
    assert body2["items"][0]["tmdb_id"] == 1010
    assert body2["items"][0]["tmdb_id"] != body["items"][0]["tmdb_id"]
    assert body2["has_more"] is False
    assert body2["next"] is None
    assert jw.paged_calls[-1] == ("night", 30, "CURSOR_1")


def test_search_marks_seen_films_with_rating_and_like(tmp_path: Path) -> None:
    hits = [
        SearchHit("Charade", 1963, None, 4808, "tm28600"),  # diary film without tmdb_id: title/year match
        SearchHit("Tootsie", 1982, None, 10661, "tm10661"),  # matched by tmdb_id despite different title
        SearchHit("Heat", 1995, None, 949, "tm949"),  # seen_film only: seen, no rating
        SearchHit("Charade", 2002, None, 1, "tm1"),  # same title, other year: unseen
    ]
    client = make_client(tmp_path, runner, StubJustWatch(search_results=hits))
    conn = db.connect(tmp_path / "t.db")
    charade = identity.find_or_create(conn, title="CHARADE", year=1963, letterboxd_slug="charade")
    tootsie = identity.find_or_create(conn, title="Tootsie (renamed)", year=1982, letterboxd_slug="tootsie")
    heat = identity.find_or_create(conn, title="Heat", year=1995, letterboxd_slug="heat")
    conn.execute("UPDATE film SET tmdb_id = 10661 WHERE id = ?", (tootsie,))
    for film_id, date, rating, liked in [
        (charade, "2020-01-01", 3.0, 1),
        (charade, "2024-01-01", 4.5, 0),  # latest rating wins; like from any entry
        (tootsie, "2021-01-01", None, 0),
    ]:
        conn.execute(
            "INSERT INTO diary_entry (film_id, watched_date, rating, liked, origin, lb_sync_state)"
            " VALUES (?, ?, ?, ?, 'letterboxd', 'synced')",
            (film_id, date, rating, liked),
        )
    library.add_seen_film(conn, heat, "recommendation", "2026-01-01T00:00:00")
    conn.commit()
    conn.close()

    results = client.get("/api/search", params={"q": "x"}).json()["items"]
    assert [(h["seen"], h["rating"], h["liked"]) for h in results] == [
        (True, 4.5, True), (True, None, False), (True, None, False), (False, None, False),
    ]

def test_search_ignores_deleted_diary_entries(tmp_path: Path) -> None:
    hits = [
        SearchHit("Charade", 1963, None, 4808, "tm28600"),
        SearchHit("Heat", 1995, None, 949, "tm949"),
    ]
    client = make_client(tmp_path, runner, StubJustWatch(search_results=hits))
    conn = db.connect(tmp_path / "t.db")
    charade = identity.find_or_create(conn, title="Charade", year=1963)
    heat = identity.find_or_create(conn, title="Heat", year=1995)
    diary_entry.insert(
        conn, charade, LogRequest(date(2020, 1, 1), rating=3.0, liked=True), origin="app"
    )
    deleted = diary_entry.insert(
        conn, charade, LogRequest(date(2024, 1, 1), rating=5.0, liked=False), origin="app"
    )
    library.delete_diary_entry(conn, deleted)
    gone = diary_entry.insert(
        conn, heat, LogRequest(date(2024, 1, 1), rating=4.0, liked=True), origin="app"
    )
    library.delete_diary_entry(conn, gone)
    conn.commit()
    conn.close()
    results = client.get("/api/search", params={"q": "x"}).json()["items"]
    assert [(h["seen"], h["rating"], h["liked"]) for h in results] == [
        (True, 3.0, True), (False, None, False),
    ]


def test_search_marks_subscribed_services_and_toutv_catalog_matches(tmp_path: Path) -> None:
    class SearchJustWatch(StubJustWatch):
        def search_paged(
            self, query: str, first: int = 30, after: str | None = None
        ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
            self.search_calls.append(query)
            return [
                (SearchHit("TOOTSIE", 1982, None, 10661, "tm10661"), (
                    StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
                    StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1"),
                )),
                (SearchHit("Charade", 1963, None, 4808, "tm28600"), (
                    StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/1"),
                )),
            ], False, None

    fake = FakeRoku()
    tmdb = StubTmdb()
    tmdb.search_results["Tootsie"] = [TmdbMovie(10661, "Tootsie", 1982)]
    # TOU.TV is first in services, but Tubi deep-links, so Tubi comes first.
    hub = build_hub(
        tmp_path / "t.db", ["toutv", "tubi"], letterboxd=Letterboxd(runner), justwatch=SearchJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=StubTouTv(), tmdb=tmdb,
    )
    hub.startup()
    hub.refresh_toutv_titles()
    r = TestClient(create_app(hub)).get("/api/search", params={"q": "tootsie"})
    assert r.status_code == 200
    assert [hit["available"] for hit in r.json()["items"]] == [["Tubi", "ICI TOU.TV"], []]


def test_film_detail_offers_toutv_only_when_film_is_in_catalog(tmp_path: Path) -> None:
    in_catalog = TouTvTitle("film", "night-of-the-living-dead", "1", "Night of the Living Dead", "", "Member", tmdb_id=10331)

    def detail_plan_ids(name: str, stub: StubTouTv) -> list[str]:
        fake = FakeRoku()
        hub = build_hub(
            tmp_path / name, ["tubi", "toutv"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
            roku=lambda: Roku("x", transport=fake.transport), toutv=stub,
        )
        hub.startup()
        seed_slug(hub)
        r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:10331"})
        assert r.status_code == 200
        return [p["service_id"] for p in r.json()["plans"]]

    assert "toutv" in detail_plan_ids("t1.db", StubTouTv([in_catalog]))
    assert "toutv" not in detail_plan_ids("t2.db", StubTouTv())


def test_film_detail_stores_toutv_deep_link_and_play_creates_session(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Night of the Living Dead"] = [TmdbMovie(10331, "Night of the Living Dead", 1968)]
    in_catalog = TouTvTitle("film", "night-of-the-living-dead", "1", "Night of the Living Dead", "", "Member")
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["toutv"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=StubTouTv([in_catalog]), tmdb=tmdb,
    )
    hub.startup()
    hub.refresh_toutv_titles()
    seed_slug(hub)
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:10331"})
    plans = {p["service_id"]: p for p in r.json()["plans"]}
    assert plans["toutv"]["kind"] == "deep_link"
    assert plans["toutv"]["content_id"] == "night-of-the-living-dead"
    assert plans["toutv"]["media_type"] == "movie"
    # play() goes through the deep link and creates a session
    film_id = r.json()["film"]["id"]
    launch = hub.start(FilmTarget(film_id, "toutv", "deep_link"))
    assert launch.plan.content_id == "night-of-the-living-dead"
    with hub.database.connect() as conn:
        session = play_session.get(conn, launch.session_id)
    assert session["service_id"] == "toutv" and session["film_id"] == film_id


def test_search_empty_query_is_bad_request(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    for params in ({"q": ""}, {"q": "   "}, {}):
        r = client.get("/api/search", params=params)
        assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_search_justwatch_failure_maps_to_502(tmp_path: Path) -> None:
    class DownJustWatch(StubJustWatch):
        def search_paged(
            self, query: str, first: int = 30, after: str | None = None
        ) -> tuple[list[tuple[SearchHit, tuple[StreamOffer, ...]]], bool, str | None]:
            raise JustWatchError("JustWatch unreachable: no route")

    client = make_client(tmp_path, runner, DownJustWatch())
    r = client.get("/api/search", params={"q": "charade"})
    assert (r.status_code, r.json()["error"]) == (502, "justwatch_error")


def test_film_lookup_by_tmdb_ref(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    calls: list[list[str]] = []

    def no_lbd(args: list[str]) -> str:
        calls.append(args)
        raise AssertionError(f"lbd called: {args}")

    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(no_lbd), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:348"})
    assert r.status_code == 200
    body = r.json()
    assert (body["film"]["title"], body["film"]["tmdb_id"], body["film"]["letterboxd_slug"]) == (
        "Alien", 348, None,
    )
    assert calls == []


def test_film_detail_returns_french_title(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.movies[580175] = TmdbDetails(580175, "Another Round", 2020, 117, "Thomas Vinterberg", None)
    tmdb.french_titles[580175] = "Alcootest"
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:580175"})
    assert r.status_code == 200
    assert r.json()["details"]["french_title"] == "Alcootest"


def test_film_detail_omits_french_title_when_same_as_english(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    tmdb.french_titles[348] = "Alien"  # identical to the English title -> not surfaced
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:348"})
    assert r.status_code == 200
    assert r.json()["details"]["french_title"] is None


def test_film_lookup_tmdb_failure_maps_to_502(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.fail = True
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    client = TestClient(create_app(hub))
    r = client.get("/api/films", params={"ref": "tmdb:999"})
    assert (r.status_code, r.json()["error"]) == (502, "tmdb_error")
    r = client.get("/api/films", params={"ref": "tmdb:999", "title": "Hinted", "year": 2001})
    assert r.status_code == 200
    assert (r.json()["film"]["title"], r.json()["film"]["year"]) == ("Hinted", 2001)


def test_film_lookup_by_unknown_tmdb_maps_to_404(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:999"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")

def test_film_lookup_by_unknown_tmdb_with_hint_is_404_and_creates_no_row(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    r = TestClient(create_app(hub)).get(
        "/api/films", params={"ref": "tmdb:999", "title": "Hinted", "year": 2001}
    )
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    with hub.database.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM film").fetchone()[0] == 0


def test_film_lookup_justwatch_hint_reuses_existing_film(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.movies[348] = TmdbDetails(348, "Alien", 1979, 117, "Ridley Scott", None)
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), tmdb=tmdb,
    )
    hub.startup()
    with hub.database.connect() as conn:
        existing = identity.find_or_create(conn, title="Alien", year=1979, justwatch_id="tm99")
    r = TestClient(create_app(hub)).get(
        "/api/films",
        params={"ref": "tmdb:348", "title": "Alien", "year": 1979, "justwatch_id": "tm99"},
    )
    assert r.status_code == 200
    assert r.json()["film"]["id"] == existing
    with hub.database.connect() as conn:
        rows = conn.execute("SELECT id, tmdb_id FROM film").fetchall()
    assert [(row["id"], row["tmdb_id"]) for row in rows] == [(existing, 348)]


def test_film_lookup_without_tmdb_key_maps_to_503(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport),
    )
    hub.startup()
    r = TestClient(create_app(hub)).get("/api/films", params={"ref": "tmdb:348"})
    assert (r.status_code, r.json()["error"]) == (503, "tmdb_unavailable")


def test_film_lookup_by_non_ref_is_bad_request(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    for ref in ("does-not-exist", "https://letterboxd.com/film/heat/"):
        r = client.get("/api/films", params={"ref": ref})
        assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_serves_ui(setup) -> None:
    client, _ = setup
    assert "tvhub" in client.get("/").text


def test_add_film_to_playlist(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    with conn:
        heat = identity.find_or_create(conn, title="Heat", year=1995, letterboxd_slug="heat")
        pid = library.local_playlist_id(conn, library.WATCHLIST)
        conn.execute(
            "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, 0, ?)",
            (pid, heat, "2026-01-01T00:00:00+00:00"),
        )
    conn.close()
    pid = client.get("/api/playlists").json()[0]["id"]
    fid = film_id(client)
    assert client.post(f"/api/playlists/{pid}/films", json={"film_id": fid}).json() == {"added": True}
    assert client.post(f"/api/playlists/{pid}/films", json={"film_id": fid}).json() == {"added": False}
    entries = client.get(f"/api/playlists/{pid}").json()["items"]
    assert [e["letterboxd_slug"] for e in entries] == ["heat", SLUG]
    for path, body in ((f"/api/playlists/999/films", {"film_id": fid}), (f"/api/playlists/{pid}/films", {"film_id": 999})):
        r = client.post(path, json=body)
        assert (r.status_code, r.json()["error"]) == (404, "not_found")
    assert [e["letterboxd_slug"] for e in client.get(f"/api/playlists/{pid}").json()["items"]] == ["heat", SLUG]


def test_playlist_json_carries_available(setup, tmp_path: Path) -> None:
    client, _ = setup
    pid = client.get("/api/playlists").json()[0]["id"]
    conn = db.connect(tmp_path / "t.db")
    with conn:
        fid = identity.find_or_create(conn, title="Heat", year=1995, letterboxd_slug="heat", justwatch_id="tm1")
        library.add_playlist_entry(conn, pid, fid, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        offers.store(
            conn, "tm1",
            [StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222")],
            datetime.now(timezone.utc).isoformat(timespec="seconds"),
        )
    conn.close()
    [entry] = client.get(f"/api/playlists/{pid}").json()["items"]
    assert entry["available"] == [rule_for("tubi").name]


def test_remove_film_from_playlist_renumbers_positions(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    with conn:
        ids = [
            identity.find_or_create(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = conn.execute("INSERT INTO playlist (name, source) VALUES ('Watchlist', 'local')").lastrowid
        for pos, fid in enumerate(ids):
            conn.execute(
                "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, fid, pos, "2026-01-01T00:00:00+00:00"),
            )
    conn.close()
    r = client.delete(f"/api/playlists/{pid}/films/{ids[1]}")
    assert (r.status_code, r.json()) == (200, {"removed": True})
    entries = client.get(f"/api/playlists/{pid}").json()["items"]
    assert [(e["letterboxd_slug"], e["position"]) for e in entries] == [("heat", 0), ("thief", 1)]


def test_playlist_search_ignores_accents_and_sort_orders(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    films = (("Ronin", 1998, "2026-01-03"), ("Amélie", 2001, "2026-01-01"), ("Heat", 1995, "2026-01-02"))
    with conn:
        pid = conn.execute("INSERT INTO playlist (name, source) VALUES ('Mine', 'local')").lastrowid
        for pos, (title, year, added) in enumerate(films):
            fid = identity.find_or_create(conn, title=title, year=year, letterboxd_slug=title.lower())
            conn.execute(
                "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, fid, pos, added),
            )
    conn.close()

    def titles(**params) -> list[str]:
        return [e["title"] for e in client.get(f"/api/playlists/{pid}", params=params).json()["items"]]

    assert titles() == ["Ronin", "Amélie", "Heat"]
    assert titles(sort="title") == ["Amélie", "Heat", "Ronin"]
    assert titles(sort="year") == ["Amélie", "Ronin", "Heat"]
    assert titles(sort="added") == ["Ronin", "Heat", "Amélie"]
    page = client.get(f"/api/playlists/{pid}", params={"q": "AMEL"}).json()
    assert ([e["title"] for e in page["items"]], page["total"]) == (["Amélie"], 1)
    page = client.get(f"/api/playlists/{pid}", params={"q": "n", "sort": "title", "limit": 1}).json()
    assert ([e["title"] for e in page["items"]], page["total"], page["next"]) == (["Ronin"], 1, None)
    assert client.get(f"/api/playlists/{pid}", params={"sort": "rating"}).status_code == 422


def test_remove_film_from_playlist_errors(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    with conn:
        pid = conn.execute("INSERT INTO playlist (name, source) VALUES ('Watchlist', 'local')").lastrowid
    conn.close()
    fid = film_id(client)
    for path in (f"/api/playlists/999/films/{fid}", f"/api/playlists/{pid}/films/{fid}"):
        r = client.delete(path)
        assert (r.status_code, r.json()["error"]) == (404, "not_found")



def test_create_rename_and_delete_playlist(setup) -> None:
    client, _ = setup
    r = client.post("/api/playlists", json={"name": "Noir", "description": "heists"})
    assert r.status_code == 200
    pid = r.json()["id"]
    assert r.json()["name"] == "Noir"
    r = client.patch(f"/api/playlists/{pid}", json={"name": "Heists"})
    assert (r.status_code, r.json()["name"]) == (200, "Heists")
    assert client.delete(f"/api/playlists/{pid}").json() == {"deleted": True}
    assert client.get(f"/api/playlists/{pid}").status_code == 404


def test_create_playlist_requires_name(setup) -> None:
    client, _ = setup
    r = client.post("/api/playlists", json={"name": "   "})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_update_and_delete_missing_playlist_404(setup) -> None:
    client, _ = setup
    assert client.patch("/api/playlists/999", json={"name": "X"}).status_code == 404
    assert client.delete("/api/playlists/999").status_code == 404


def test_move_film_in_playlist(setup, tmp_path: Path) -> None:
    client, _ = setup
    conn = db.connect(tmp_path / "t.db")
    with conn:
        ids = [
            identity.find_or_create(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = conn.execute("INSERT INTO playlist (name, source) VALUES ('P', 'local')").lastrowid
        for pos, fid in enumerate(ids):
            conn.execute(
                "INSERT INTO playlist_entry (playlist_id, film_id, position, added_at) VALUES (?, ?, ?, ?)",
                (pid, fid, pos, "2026-01-01T00:00:00+00:00"),
            )
    conn.close()
    r = client.post(f"/api/playlists/{pid}/films/{ids[2]}/move", json={"position": 0})
    assert (r.status_code, r.json()) == (200, {"moved": True})
    entries = client.get(f"/api/playlists/{pid}").json()["items"]
    assert [e["letterboxd_slug"] for e in entries] == ["thief", "heat", "ronin"]
    # missing film / playlist
    assert client.post(f"/api/playlists/{pid}/films/999/move", json={"position": 0}).status_code == 404
    assert client.post(f"/api/playlists/999/films/{ids[0]}/move", json={"position": 0}).status_code == 404


def test_log_film_creates_diary_entry_and_marks_seen(setup, tmp_path: Path) -> None:
    client, _ = setup
    fid = film_id(client)
    r = client.post(f"/api/films/{fid}/log", json={"watched_date": "2026-12-19", "rating": 4.0, "liked": True})
    assert r.status_code == 200
    assert r.json()["lb_sync_state"] == "pending"
    entry = next(d for d in client.get("/api/diary").json()["items"] if d["film_id"] == fid)
    assert (entry["watched_date"], entry["rating"], entry["origin"]) == ("2026-12-19", 4.0, "app")
    conn = db.connect(tmp_path / "t.db")
    try:
        assert conn.execute("SELECT 1 FROM seen_film WHERE film_id = ?", (fid,)).fetchone() is not None
    finally:
        conn.close()


def test_log_film_clears_continue_watching(setup, tmp_path: Path) -> None:
    client, _ = setup
    fid = film_id(client)
    conn = db.connect(tmp_path / "t.db")
    with conn:
        service = conn.execute("SELECT id FROM service LIMIT 1").fetchone()[0]
        conn.execute(
            "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check) "
            "VALUES (?, ?, 'open', 'unfinished', '2026-12-18T20:00:00+00:00', 'ok')",
            (fid, service),
        )
        conn.execute(
            "INSERT INTO play_session (film_id, service_id, plan, status, started_at, launch_check) "
            "VALUES (?, ?, 'open', 'playing', '2026-12-19T20:00:00+00:00', 'ok')",
            (fid, service),
        )
    conn.close()
    client.post(f"/api/films/{fid}/log", json={"watched_date": "2026-12-19"})
    conn = db.connect(tmp_path / "t.db")
    try:
        statuses = [r[0] for r in conn.execute("SELECT status FROM play_session WHERE film_id = ?", (fid,))]
    finally:
        conn.close()
    assert statuses == ["finished", "finished"]
    assert client.get("/api/sessions/current").json()["open"] is None


def test_log_film_errors(setup) -> None:
    client, _ = setup
    r = client.post("/api/films/999/log", json={"watched_date": "2026-12-19"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    r = client.post(f"/api/films/{film_id(client)}/log", json={"watched_date": "2026-12-19", "rating": 4.3})
    assert r.status_code == 422


def test_unknown_playlist_is_404(setup) -> None:
    client, _ = setup
    r = client.get("/api/playlists/999")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def make_toutv_client(tmp_path: Path, stub: StubTouTv) -> tuple[TestClient, FakeRoku]:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=stub,
    )
    hub.startup()
    return TestClient(create_app(hub)), fake


def test_toutv_titles_fetch_once_then_serve_cache_by_kind(tmp_path: Path) -> None:
    stub = StubTouTv()
    client, _ = make_toutv_client(tmp_path, stub)
    films = [
        {"kind": "film", "slug": "calamity-une-enfance-de-martha-jane-cannary", "key": "2424973317",
         "title": "Calamity, une enfance de Martha Jane Cannary", "info": "Animation | 82 min", "tier": "Member",
         "image_url": "", "tmdb_id": None, "year": None, "poster_url": None},
        {"kind": "film", "slug": "tootsie", "key": "2424982893", "title": "Tootsie",
         "info": "Drame | 117 min", "tier": "Premium",
         "image_url": "https://images.tou.tv/tootsie.jpg?im=Resize=(320)",
         "tmdb_id": None, "year": None, "poster_url": None},
    ]
    series = [
        {"kind": "serie", "slug": "antigang", "key": "2424975838", "title": "Antigang",
         "info": "Crime et police | 2 saisons", "tier": "Member", "image_url": "",
         "tmdb_id": None, "year": None, "poster_url": None},
    ]
    r = client.get("/api/toutv/titles")
    assert r.status_code == 200 and r.json()["items"] == films
    assert stub.calls == 1
    assert client.get("/api/toutv/titles", params={"kind": "film"}).json()["items"] == films
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).json()["items"] == series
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
         "info": "Comédie et humour | 89 min", "tier": "Member", "image_url": "",
         "tmdb_id": None, "year": None, "poster_url": None},
        {"kind": "serie", "slug": "les-invincibles", "key": "2424900001", "title": "Les Invincibles",
         "info": "Comédie | 3 saisons", "tier": "Premium", "image_url": "",
         "tmdb_id": None, "year": None, "poster_url": None},
    ]
    assert stub.calls == 2
    assert client.get("/api/toutv/titles").json()["items"] == r.json()[:1]
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).json()["items"] == r.json()[1:]


def _hub_toutv(tmp_path: Path, stub_toutv: StubTouTv, tmdb: StubTmdb) -> Hub:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["toutv"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=stub_toutv, tmdb=tmdb,
    )
    hub.startup()
    return hub


def _film(title: str, info: str = "Drame | 117 min") -> TouTvTitle:
    return TouTvTitle("film", title.casefold().replace(" ", "-"), "1", title, info, "Member")


def test_refresh_matches_single_and_ambiguous_and_unmatched_titles(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Tootsie"] = [TmdbMovie(10661, "Tootsie", 1982, poster_path="/tootsie.jpg")]
    # ambiguous: two exact "Heat" titles, one within ±5 min of 117, one not
    tmdb.search_results["Heat"] = [
        TmdbMovie(949, "Heat", 1995, poster_path="/heat95.jpg"),
        TmdbMovie(99999, "Heat", 1986, poster_path="/heat86.jpg"),
    ]
    tmdb.movies[949] = TmdbDetails(949, "Heat", 1995, 170, "M. Mann", None)
    tmdb.movies[99999] = TmdbDetails(99999, "Heat", 1986, 120, "X", None)
    tmdb.search_results["Unmatched"] = []
    stub = StubTouTv([
        _film("Tootsie", "Drame | 117 min"),
        _film("Heat", "Drame | 117 min"),  # 117±5 → 120, not 170
        _film("Unmatched", "Drame | 90 min"),
    ])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: (r["tmdb_id"], r["year"], r["poster_url"])
                for r in library.list_toutv_titles(conn, "film")}
    assert rows["tootsie"] == (10661, 1982, "https://image.tmdb.org/t/p/w342/tootsie.jpg")
    assert rows["heat"][0] == 99999  # runtime-resolved
    assert rows["unmatched"] == (None, None, None)


def test_refresh_matches_french_translation_via_language_fr_ca(tmp_path: Path) -> None:
    # "Une éducation" is a pure French translation of "An Education": the en-US search
    # returns only the English title, so it's retried with language=fr-CA.
    tmdb = StubTmdb()
    tmdb.search_results["Une éducation"] = [
        TmdbMovie(12049, "An Education", 2009, poster_path="/edu.jpg", original_title="An Education")
    ]
    tmdb.fr_ca_search_results["Une éducation"] = [
        TmdbMovie(12049, "Une éducation", 2009, poster_path="/edu.jpg", original_title="An Education")
    ]
    stub = StubTouTv([_film("Une éducation")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: (r["tmdb_id"], r["year"]) for r in library.list_toutv_titles(conn, "film")}
    assert rows["une-éducation"] == (12049, 2009)


def test_refresh_matches_quebec_only_translation_via_language_fr_ca(tmp_path: Path) -> None:
    # "Alcootest" is the Québec (fr-CA) title of "Druk"; the France title is "Drunk", so
    # language=fr would return "Drunk" and miss — only fr-CA recovers it.
    tmdb = StubTmdb()
    tmdb.search_results["Alcootest"] = [
        TmdbMovie(580175, "Another Round", 2020, poster_path="/druk.jpg", original_title="Druk")
    ]
    tmdb.fr_ca_search_results["Alcootest"] = [
        TmdbMovie(580175, "Alcootest", 2020, poster_path="/druk.jpg", original_title="Druk")
    ]
    stub = StubTouTv([_film("Alcootest", "Drame | 116 min")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: (r["tmdb_id"], r["year"]) for r in library.list_toutv_titles(conn, "film")}
    assert rows["alcootest"] == (580175, 2020)


def test_refresh_matches_via_original_title(tmp_path: Path) -> None:
    # French-original film whose TMDB title is English; matched via original_title.
    tmdb = StubTmdb()
    tmdb.search_results["Les Invasions Barbares"] = [
        TmdbMovie(11013, "The Barbarian Invasions", 2003, poster_path="/inv.jpg",
                  original_title="Les invasions barbares")
    ]
    stub = StubTouTv([_film("Les Invasions Barbares")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: r["tmdb_id"] for r in library.list_toutv_titles(conn, "film")}
    assert rows["les-invasions-barbares"] == 11013


def test_refresh_matches_parenthetical_english_title(tmp_path: Path) -> None:
    # "Philadelphie (Philadelphia)" only matches once the parenthetical English title is tried.
    tmdb = StubTmdb()
    tmdb.search_results["Philadelphie (Philadelphia)"] = []
    tmdb.search_results["Philadelphie"] = []
    tmdb.search_results["Philadelphia"] = [TmdbMovie(454, "Philadelphia", 1993)]
    stub = StubTouTv([_film("Philadelphie (Philadelphia)")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: r["tmdb_id"] for r in library.list_toutv_titles(conn, "film")}
    assert rows["philadelphie-(philadelphia)"] == 454


def test_refresh_matches_parenthetical_french_base(tmp_path: Path) -> None:
    # "Insaisissable (Now You See Me)" matches via the French base, not the parenthetical.
    tmdb = StubTmdb()
    tmdb.search_results["Insaisissable (Now You See Me)"] = []
    tmdb.search_results["Insaisissable"] = [TmdbMovie(75656, "Insaisissable", 2013)]
    stub = StubTouTv([_film("Insaisissable (Now You See Me)")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: r["tmdb_id"] for r in library.list_toutv_titles(conn, "film")}
    assert rows["insaisissable-(now-you-see-me)"] == 75656


def test_refresh_tmdb_error_leaves_only_that_title_unmatched(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Good"] = [TmdbMovie(1, "Good", 2000)]
    tmdb.fail_titles.add("Bad")
    stub = StubTouTv([_film("Good"), _film("Bad")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()  # must not raise
    with hub.database.connect() as conn:
        rows = {r["slug"]: r["tmdb_id"] for r in library.list_toutv_titles(conn, "film")}
    assert rows == {"good": 1, "bad": None}


def test_refresh_keeps_matched_slug_without_tmdb_call(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Tootsie"] = [TmdbMovie(10661, "Tootsie", 1982, poster_path="/t.jpg")]
    stub = StubTouTv([_film("Tootsie")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    assert tmdb.calls.count("search") == 1
    hub.refresh_toutv_titles()  # same catalog: slug already matched, no new search
    assert tmdb.calls.count("search") == 1


def test_refresh_runtime_unresolved_leaves_null(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    # two exact "Heat" titles, neither within ±5 min of 90
    tmdb.search_results["Heat"] = [TmdbMovie(949, "Heat", 1995), TmdbMovie(99999, "Heat", 1986)]
    tmdb.movies[949] = TmdbDetails(949, "Heat", 1995, 170, "M. Mann", None)
    tmdb.movies[99999] = TmdbDetails(99999, "Heat", 1986, 150, "X", None)
    stub = StubTouTv([_film("Heat", "Drame | 90 min")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    with hub.database.connect() as conn:
        rows = {r["slug"]: r["tmdb_id"] for r in library.list_toutv_titles(conn, "film")}
    assert rows["heat"] is None


def test_refresh_never_matches_series(tmp_path: Path) -> None:
    tmdb = StubTmdb()
    tmdb.search_results["Antigang"] = [TmdbMovie(1, "Antigang", 2020)]
    stub = StubTouTv([TouTvTitle("serie", "antigang", "1", "Antigang", "", "Member")])
    hub = _hub_toutv(tmp_path, stub, tmdb)
    hub.refresh_toutv_titles()
    assert tmdb.calls.count("search") == 0  # séries never matched
    with hub.database.connect() as conn:
        row = library.list_toutv_titles(conn, "serie")[0]
    assert row["tmdb_id"] is None


def test_toutv_launch_sends_film_as_movie(tmp_path: Path) -> None:
    client, fake = make_toutv_client(tmp_path, StubTouTv())
    assert client.get("/api/toutv/titles").status_code == 200
    fake.calls.clear()
    r = client.post(f"/api/toutv/titles/film/{TOUTV_FILMS[0].slug}/launch")
    assert r.status_code == 200
    body = r.json()
    assert body["session_id"] is not None
    assert body["plan"]["content_id"] == TOUTV_FILMS[0].slug
    assert [c for c in fake.calls if c[0] == "POST"] == [
        ("POST", "/launch/634176?contentId=calamity-une-enfance-de-martha-jane-cannary&mediaType=movie"),
    ]


def test_toutv_launch_sends_series_as_series(tmp_path: Path) -> None:
    client, fake = make_toutv_client(tmp_path, StubTouTv())
    assert client.get("/api/toutv/titles", params={"kind": "serie"}).status_code == 200
    fake.calls.clear()
    r = client.post(f"/api/toutv/titles/serie/{TOUTV_SERIES[0].slug}/launch")
    assert r.status_code == 200
    body = r.json()
    assert body["session_id"] is None
    assert body["plan"]["content_id"] == "antigang"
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
    assert [c for c in fake.calls if c[0] == "POST"] == [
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
    assert len(client.get("/api/toutv/titles").json()["items"]) == 2
    assert len(client.get("/api/toutv/titles", params={"kind": "serie"}).json()["items"]) == 1
    stub.fail = True
    r = client.post("/api/toutv/refresh")
    assert (r.status_code, r.json()["error"]) == (502, "toutv_error")
    assert len(client.get("/api/toutv/titles").json()["items"]) == 2
    assert len(client.get("/api/toutv/titles", params={"kind": "serie"}).json()["items"]) == 1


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


def test_now_playing_reports_tv_state_only(setup) -> None:
    client, fake = setup
    assert client.get("/api/now-playing").json() == {
        "app": None, "state": "close", "position_s": None, "duration_s": None,
    }
    client.post(f"/api/films/{film_id(client)}/play", json={"service_id": "tubi", "kind": "open"})
    fake.state, fake.position_ms, fake.duration_ms = "play", 61_000, 6_799_000
    assert client.get("/api/now-playing").json() == {
        "app": {"id": "41468", "name": "Tubi - Free Movies & TV"},
        "state": "play", "position_s": 61, "duration_s": 6799,
    }


def test_db_unreachable_is_503(setup, monkeypatch) -> None:
    from tvhub.errors import DbUnreachable

    client, _ = setup

    def down() -> list[dict]:
        raise DbUnreachable("turso down")

    monkeypatch.setattr(Hub, "playlists", lambda self: down())
    resp = client.get("/api/playlists")
    assert resp.status_code == 503
    assert resp.json() == {"error": "db_unreachable", "detail": "turso down"}
def make_sync_client(tmp_path: Path, run=runner, *, letterboxd_sync: bool) -> TestClient:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(run, entry=run), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
        letterboxd_sync=letterboxd_sync,
    )
    hub.startup()
    seed_slug(hub)
    return TestClient(create_app(hub))


def log_a_session(client: TestClient) -> dict:
    fid = film_id(client)
    session_id = client.post(
        f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "open"}
    ).json()["session_id"]
    r = client.post(
        f"/api/films/{fid}/log", json={"watched_date": "2026-12-16", "rating": 4.5, "session_id": session_id}
    )
    assert r.status_code == 200
    return r.json()


def test_log_then_background_sync(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        return runner(args)

    client = make_sync_client(tmp_path, run, letterboxd_sync=True)
    body = log_a_session(client)
    assert body["lb_sync_state"] == "pending"
    status = client.get("/api/letterboxd/status").json()
    assert status["enabled"] is True
    assert status["counts"]["synced"] == 1
    assert any(args[0] == "log" for args in calls)


def test_sync_disabled_returns_409_and_posts_nothing(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        return runner(args)

    client = make_sync_client(tmp_path, run, letterboxd_sync=False)
    assert log_a_session(client)["lb_sync_state"] == "pending"
    r = client.post("/api/letterboxd/sync")
    assert (r.status_code, r.json()["error"]) == (409, "sync_disabled")
    status = client.get("/api/letterboxd/status").json()
    assert (status["enabled"], status["counts"]["pending"]) == (False, 1)
    assert not any(args[0] == "log" for args in calls)


def test_sync_with_missing_lbd_returns_503(tmp_path: Path) -> None:
    def missing(args: list[str]) -> str:
        raise LbdMissing(" ".join(args), "lbd not installed")

    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(missing), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, letterboxd_sync=True,
    )
    hub.startup()
    seed_slug(hub)
    client = TestClient(create_app(hub))
    with hub.database.connect() as conn:
        fid = identity.find_or_create(conn, title="Heat", year=1995, letterboxd_slug="heat")
        diary_entry.insert(conn, fid, LogRequest(date(2026, 12, 16)), origin="app")
    r = client.post("/api/letterboxd/sync")
    assert r.status_code == 503
    assert r.json()["error"] == "letterboxd_unavailable"


def test_edit_and_delete_diary_entry(tmp_path: Path) -> None:
    client = make_sync_client(tmp_path, runner, letterboxd_sync=True)
    log_a_session(client)
    entry = client.get("/api/diary").json()["items"][0]
    assert entry["lb_sync_state"] == "synced"
    r = client.patch(
        f"/api/diary/{entry['id']}",
        json={"watched_date": "2026-12-17", "rating": 5.0, "review": "Edited", "liked": True,
              "rewatch": False, "tags": ["x"]},
    )
    assert r.status_code == 200
    assert r.json()["lb_sync_state"] == "dirty"
    assert client.get("/api/diary").json()["items"][0]["lb_sync_state"] == "dirty"
    r = client.delete(f"/api/diary/{entry['id']}")
    assert (r.status_code, r.json()) == (200, {"deleted": entry["id"]})
    assert client.get("/api/diary").json() == {"items": [], "has_more": False, "next": None, "total": 0}
    body = {"watched_date": "2026-12-17", "rating": 5.0}
    for resp in (
        client.patch("/api/diary/999", json=body),
        client.delete("/api/diary/999"),
        client.patch(f"/api/diary/{entry['id']}", json=body),
        client.delete(f"/api/diary/{entry['id']}"),
    ):
        assert (resp.status_code, resp.json()["error"]) == (404, "not_found")


def test_diary_patch_and_delete_trigger_background_sync(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        if args[0] == "log":
            return '{"logEntry": {"id": "lb-1"}}'
        if args[0] in ("edit", "delete"):
            return '{"status": 200}'
        return runner(args)

    client = make_sync_client(tmp_path, run, letterboxd_sync=True)
    log_a_session(client)
    entry = client.get("/api/diary").json()["items"][0]
    assert entry["lb_sync_state"] == "synced"
    calls.clear()
    r = client.patch(
        f"/api/diary/{entry['id']}",
        json={"watched_date": "2026-12-17", "rating": 5.0, "review": "Edited", "liked": True,
              "rewatch": False, "tags": []},
    )
    assert r.status_code == 200
    assert any(args[0] == "edit" for args in calls)
    assert client.get("/api/diary").json()["items"][0]["lb_sync_state"] == "synced"
    r = client.delete(f"/api/diary/{entry['id']}")
    assert r.status_code == 200
    assert any(args[0] == "delete" for args in calls)
    assert client.get("/api/diary").json()["items"] == []


def test_sync_endpoint_returns_full_report(tmp_path: Path) -> None:
    client = make_sync_client(tmp_path, runner, letterboxd_sync=True)
    r = client.post("/api/letterboxd/sync")
    assert r.status_code == 200
    assert r.json() == {"synced": 0, "updated": 0, "deleted": 0, "failed": [], "planned": []}


def test_retry_pending_removed_and_startup_syncs_pending(tmp_path: Path) -> None:
    assert not hasattr(Hub, "retry_pending")
    client = make_sync_client(tmp_path, runner, letterboxd_sync=False)
    log_a_session(client)
    assert client.get("/api/letterboxd/status").json()["counts"]["pending"] == 1
    calls: list[list[str]] = []

    def run(args: list[str]) -> str:
        calls.append(args)
        return runner(args)

    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(run), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, letterboxd_sync=True,
    )
    hub.startup()
    assert hub.letterboxd_status().counts["synced"] == 1
    assert any(args[0] == "log" for args in calls)


def test_api_json_is_not_cached_but_icons_are(setup) -> None:
    client, _ = setup
    assert client.get("/api/diary").headers["cache-control"] == "no-store"
    assert client.get("/api/remote/apps/13/icon").headers["cache-control"] == "max-age=86400"
    assert client.get("/").headers["cache-control"] == "no-cache"


def test_devices_endpoints(setup) -> None:
    client, _ = setup
    assert client.get("/api/devices").json() == []
    r = client.put("/api/devices/aa:bb:cc:dd:ee:ff", json={"name": "Salon", "location": "Home", "model": "Sharp"})
    assert r.status_code == 200
    assert r.json()["name"] == "Salon"
    assert client.get("/api/devices").json()[0]["mac"] == "aa:bb:cc:dd:ee:ff"
    r = client.put("/api/devices/aa:bb:cc:dd:ee:ff", json={"location": "Mom's Home"})
    assert r.json()["name"] == "Salon" and r.json()["location"] == "Mom's Home"
    assert client.delete("/api/devices/aa:bb:cc:dd:ee:ff").json() == {"deleted": "aa:bb:cc:dd:ee:ff"}
    assert client.get("/api/devices").json() == []


def test_services_endpoints(setup) -> None:
    client, _ = setup
    services = client.get("/api/services").json()
    tubi = next(s for s in services if s["id"] == "tubi")
    assert tubi["subscribed"] is True and tubi["deep_linkable"] is True and tubi["channel_id"] == "41468"
    crave = next(s for s in services if s["id"] == "crave")
    assert crave["deep_linkable"] is False
    r = client.put("/api/services", json={"services": [{"id": "crave", "channel_id": "12"}, {"id": "tubi"}]})
    assert r.status_code == 200
    assert [s["id"] for s in r.json() if s["subscribed"]] == ["crave", "tubi"]
    assert next(s for s in r.json() if s["id"] == "crave")["channel_id"] == "12"
    r = client.put("/api/services", json={"services": [{"id": "netflix"}]})
    assert (r.status_code, r.json()["error"]) == (400, "bad_request")


def test_diary_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    with db.connect(tmp_path / "t.db") as conn, conn:
        for n in range(5):
            fid = identity.find_or_create(conn, title=f"Film {n}", year=2000 + n, letterboxd_slug=f"film-{n}")
            diary_entry.insert(conn, fid, LogRequest(watched_date=date(2026, 12, 20 - n)), origin="app")
    r = client.get("/api/diary", params={"limit": 2})
    assert r.status_code == 200
    body = r.json()
    assert len(body["items"]) == 2
    assert body["total"] == 5
    assert body["has_more"] is True
    assert body["next"] == "2"
    r2 = client.get("/api/diary", params={"offset": body["next"], "limit": 2})
    assert r2.json()["items"][0]["id"] != body["items"][0]["id"]


def test_playlist_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    with db.connect(tmp_path / "t.db") as conn, conn:
        ids = [identity.find_or_create(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(4)]
        pid = library.local_playlist_id(conn, "À voir")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    r = client.get(f"/api/playlists/{pid}", params={"limit": 3})
    body = r.json()
    assert "playlist" in body and len(body["items"]) == 3
    assert body["total"] == 4
    assert body["has_more"] is True
    assert body["next"] == "3"


def test_toutv_titles_pages(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    titles = [TouTvTitle("film", f"slug{n}", f"key{n}", f"Title {n}", "info", "tier") for n in range(6)]
    with db.connect(tmp_path / "t.db") as conn, conn:
        library.replace_toutv_titles(conn, titles, NOW)
    r = client.get("/api/toutv/titles", params={"kind": "film", "limit": 4})
    body = r.json()
    assert len(body["items"]) == 4
    assert body["total"] == 6
    assert body["has_more"] is True
    assert body["next"] == "4"


def test_diary_limit_clamped(tmp_path: Path) -> None:
    client = make_client(tmp_path, runner)
    with db.connect(tmp_path / "t.db") as conn, conn:
        for n in range(2):
            fid = identity.find_or_create(conn, title=f"Film {n}", year=2000 + n, letterboxd_slug=f"film-{n}")
            diary_entry.insert(conn, fid, LogRequest(watched_date=date(2026, 12, 20 - n)), origin="app")
    r = client.get("/api/diary", params={"limit": 999})
    assert r.status_code == 200
    assert len(r.json()["items"]) == 2
    r0 = client.get("/api/diary", params={"limit": 0})
    assert r0.status_code == 200
    body = r0.json()
    assert len(body["items"]) == 1
    assert body["has_more"] is True


def test_log_and_feedback_bodies_build_the_same_request() -> None:
    fields = {"rating": 3.5, "review": "  ", "liked": True, "rewatch": True, "tags": [" a ", "", "b"]}
    day = date(2026, 12, 20)
    log = LogBody(watched_date=day, **fields).log_request()
    feedback = FeedbackBody(status="seen", watched_date=day, **fields).log_request()
    assert log == feedback == LogRequest(day, rating=3.5, review=None, liked=True, rewatch=True, tags=("a", "b"))
