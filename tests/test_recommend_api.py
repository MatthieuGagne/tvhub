import json
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from tvhub import db, identity, library
from tvhub.api import create_app
from tvhub.config import RecommendConfig
from tvhub.deepseek import DeepSeekClient
from tvhub.letterboxd import Letterboxd
from tvhub.models import LogRequest, SearchHit, StreamOffer
from tvhub.reco import artifacts as art
from tvhub.reco import ranker as reco_ranker
from tvhub.reco.features import FEATURE_NAMES
from tvhub.roku import Roku
from tvhub.tmdb import TmdbDetails, TmdbMovie


def runner_factory(logged: list[list[str]]):
    def runner(args: list[str]) -> str:
        logged.append(args)
        if args[0] == "web":
            path = args[2]
            if path.startswith("/tmdb/"):
                slug = {"101": "alpha", "102": "beta"}.get(path.strip("/").split("/")[-1], "none")
                return f'<meta property="og:url" content="https://letterboxd.com/film/{slug}/">'
            tmdb = {"alpha": 101, "beta": 102}.get(path.strip("/").split("/")[-1], 0)
            return f'<body data-tmdb-id="{tmdb}">'
        if args[0] == "whoami":
            return '{"username": "tester"}'
        if args[0] == "log":
            return json.dumps({"id": "logged"})
        raise AssertionError(f"unexpected lbd call: {args}")

    return runner


class SearchJustWatch(StubJustWatch):
    def __init__(self) -> None:
        super().__init__()
        self._hits = {
            "Alpha": SearchHit("Alpha", 2000, "https://images.justwatch.com/a.jpg", 101, "tm-1"),
            "Beta": SearchHit("Beta", 2001, "https://images.justwatch.com/b.jpg", 102, "tm-2"),
        }
        self._offers = (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),)

    def search(self, query: str):
        self.search_calls.append(query)
        hit = self._hits.get(query)
        return [(hit, self._offers)] if hit else []


class FakeLLM:
    def __init__(self, responses: list[dict]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def require_key(self) -> None:
        return None

    def complete_json(self, system: str, user: str) -> dict:
        self.calls.append((system, user))
        return self.responses.pop(0)


RESPONSES = [
    {"proposals": [
        {"title": "Alpha", "year": 2000, "reason": "fits taste"},
        {"title": "Beta", "year": 2001, "reason": "pool pick"},
    ]},
    {"ranking": {"gem": [
        {"id": 101, "reason": "fits taste"},
        {"id": 102, "reason": "pool pick"},
    ]}},
]


def make_tmdb() -> StubTmdb:
    tmdb = StubTmdb()
    tmdb.people["Test Director"] = 10
    for ident, title, year, avg in ((101, "Alpha", 2000, 8.5), (102, "Beta", 2001, 8.0)):
        details = TmdbDetails(
            ident, title, year, 100, "Dir", None,
            directors=((10, "Dir"),), cast=((20, "Actor"),), keywords=((50, "crime"),),
            release_date=f"{year}-01-01", vote_average=avg, vote_count=600,
        )
        tmdb.movies[ident] = details
        movie = TmdbMovie(ident, title, year, avg, 600, details.release_date)
        tmdb.search_results[title] = [movie]
        if ident == 101:
            tmdb.recs[LOVED_TMDB_ID] = [movie]
    tmdb.movies[LOVED_TMDB_ID] = TmdbDetails(
        LOVED_TMDB_ID, "Loved", 1990, 100, "Dir", None,
        directors=((10, "Test Director"),), release_date="1990-01-01", vote_count=600,
    )
    tmdb.discover_results = [
        tmdb.search_results["Alpha"][0],
        tmdb.search_results["Beta"][0],
    ]
    return tmdb


# A 5-star diary film by the favourite director: TMDB recommendations from it bring in Alpha.
LOVED_TMDB_ID = 103


def seed_loved_film(db_path: Path) -> None:
    conn = db.connect(db_path)
    try:
        with conn:
            film_id = identity.find_or_create(conn, title="Loved", year=1990, tmdb_id=LOVED_TMDB_ID)
            library.add_diary_entry(
                conn, film_id, LogRequest(watched_date=date(2026, 12, 1), rating=5.0), origin="app"
            )
    finally:
        conn.close()


def make_client(tmp_path: Path, llm, logged: list[list[str]]) -> TestClient:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db",
        ["tubi"],
        letterboxd=Letterboxd(runner_factory(logged)),
        justwatch=SearchJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport),
        sleep=lambda s: None,
        tmdb=make_tmdb(),
        deepseek=llm,
        recommend=RecommendConfig(
            slot_new=0, slot_gem=2, slot_classic=0,
            favourite_directors=("Test Director",), cooldown_days=30,
            chunk_size=2, pool_floor=2,
        ),
        letterboxd_sync=True,
    )
    hub.startup()
    seed_loved_film(tmp_path / "t.db")
    logged.clear()
    return TestClient(create_app(hub))


MOOD_PARSE = {
    "anchors": [], "genres": [], "keywords": [], "era": {"from": 1990, "to": 2010},
    "vibe": "classic",
}
MOOD_RANK = {"ranking": {"gem": [{"id": 101, "reason": "fits your mood"}]}}


def test_mood_endpoints_set_list_and_clear(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM([MOOD_PARSE, MOOD_RANK]), [])
    resp = client.post("/api/recommendations/mood", json={"prompt": "classic 90s movies", "once": False})
    assert resp.status_code == 202
    assert resp.json()["mood"]["status"] in ("parsing", "filling", "ok")
    got = client.get("/api/recommendations").json()
    assert got["mood"]["prompt"] == "classic 90s movies"
    assert got["mood"]["status"] == "ok"  # TestClient runs the background task before returning
    cleared = client.delete("/api/recommendations/mood")
    assert cleared.status_code == 200
    assert cleared.json()["mood"] is None


def test_recommendations_empty(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    body = client.get("/api/recommendations").json()
    assert body["batch"] is None
    assert body["items"] == []
    assert body["maybe_later"] == []
    assert body["queue_size"] == 0


def test_refresh_then_get_lists_resolved_items(tmp_path: Path) -> None:
    logged: list[list[str]] = []
    client = make_client(tmp_path, FakeLLM(RESPONSES), logged)
    r = client.post("/api/recommendations/refresh")
    assert r.status_code == 200
    assert r.json()["status"] == "running"
    body = client.get("/api/recommendations").json()
    assert body["status"] == "ok"
    assert [i["title"] for i in body["items"]] == ["Alpha", "Beta"]
    alpha = body["items"][0]
    assert alpha["source"] == "both"
    assert alpha["available"] == "Tubi"
    assert alpha["feedback"] is None
    assert body["items"][1]["source"] == "llm"
    assert logged == []


def test_recommendations_include_slots_and_stats(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    client.post("/api/recommendations/refresh")
    body = client.get("/api/recommendations").json()
    alpha = body["items"][0]
    assert alpha["slot"] == "gem"
    assert alpha["taste_score"] is not None
    assert alpha["llm_rank_score"] is None
    assert alpha["ranker_fit"] is None
    assert alpha["vote_average"] == 8.5
    assert alpha["vote_count"] == 600
    stats = body["batch"]["stats"]
    assert isinstance(stats, dict)
    assert isinstance(stats["drops"], dict)
    assert stats["degraded"] is False


def test_recommendations_expose_ranker_fit_when_model_active(tmp_path: Path) -> None:
    logged: list[list[str]] = []
    client = make_client(tmp_path, FakeLLM(RESPONSES), logged)
    rows = [([1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), 1, 1.0) for _ in range(20)]
    rows += [([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2), 0, 1.0) for _ in range(20)]
    model = reco_ranker.train(rows).model_to_string()
    conn = db.connect(tmp_path / "t.db")
    try:
        with conn:
            version = conn.execute(
                "INSERT INTO reco_version (created_at) VALUES (?)",
                ("2026-12-20T00:00:00+00:00",),
            ).lastrowid
        art.put_model(
            conn, int(version), model, {"ndcg": 0.5, "hit_rate": 0.5},
            "2026-12-20T00:00:00+00:00",
        )
    finally:
        conn.close()
    client.post("/api/recommendations/refresh")
    body = client.get("/api/recommendations").json()
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert "ranker_fit" in item
        assert item["ranker_fit"] is not None
        assert item["ranker_fit"] == item["pool_score"]
        assert item["score"] == round(item["ranker_fit"], 1)


def test_feedback_not_seen_moves_item_to_maybe_later(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    r = client.post(f"/api/recommendations/{item_id}/feedback", json={"status": "not_seen"})
    assert r.status_code == 200
    assert r.json()["item"]["feedback"] == "not_seen"
    body = client.get("/api/recommendations").json()
    assert [i["title"] for i in body["maybe_later"]] == ["Alpha"]
    assert "Alpha" not in [i["title"] for i in body["items"]]


def test_feedback_dismissed_removes_item_from_list(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    client.post(f"/api/recommendations/{item_id}/feedback", json={"status": "dismissed"})
    body = client.get("/api/recommendations").json()
    assert "Alpha" not in [i["title"] for i in body["items"]]
    assert body["maybe_later"] == []


def test_feedback_seen_logs_to_letterboxd_and_local_diary(tmp_path: Path) -> None:
    logged: list[list[str]] = []
    client = make_client(tmp_path, FakeLLM(RESPONSES), logged)
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    r = client.post(
        f"/api/recommendations/{item_id}/feedback",
        json={"status": "seen", "watched_date": "2026-12-17", "rating": 4.5, "liked": True},
    )
    assert r.status_code == 200
    assert r.json()["lb_sync_state"] == "pending"
    assert any(args[0] == "log" and "letterboxd.com/film/alpha/" in args[1] for args in logged)
    diary = client.get("/api/diary").json()["items"]
    entry = next(d for d in diary if d["title"] == "Alpha")
    assert (entry["rating"], entry["lb_sync_state"]) == (4.5, "synced")


def test_feedback_errors(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    r = client.post("/api/recommendations/999/feedback", json={"status": "not_seen"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    r = client.post(f"/api/recommendations/{item_id}/feedback", json={"status": "bogus"})
    assert r.status_code == 422


def test_refresh_missing_key_maps_to_503(tmp_path: Path) -> None:
    logged: list[list[str]] = []
    no_key = DeepSeekClient(api_key="")
    client = make_client(tmp_path, no_key, logged)
    r = client.post("/api/recommendations/refresh")
    assert (r.status_code, r.json()["error"]) == (503, "deepseek_unavailable")


def _dismissed_item(client: TestClient) -> int:
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    client.post(f"/api/recommendations/{item_id}/feedback", json={"status": "dismissed"})
    return item_id


def test_reason_is_stored_and_can_be_replaced(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    item_id = _dismissed_item(client)
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "known"})
    assert r.status_code == 200
    assert (r.json()["item"]["feedback"], r.json()["item"]["feedback_reason"]) == ("dismissed", "known")
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "weak"})
    assert r.json()["item"]["feedback_reason"] == "weak"


def test_genre_reason_is_no_longer_accepted(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    item_id = _dismissed_item(client)
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "genre"})
    assert r.status_code == 422


def test_not_in_the_mood_moves_the_film_to_maybe_later(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    item_id = _dismissed_item(client)
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "mood"})
    assert (r.json()["item"]["feedback"], r.json()["item"]["feedback_reason"]) == ("not_seen", None)
    body = client.get("/api/recommendations").json()
    assert [i["id"] for i in body["maybe_later"]] == [item_id]


def test_reason_errors(tmp_path: Path) -> None:
    client = make_client(tmp_path, FakeLLM(RESPONSES), [])
    r = client.post("/api/recommendations/999/reason", json={"reason": "known"})
    assert (r.status_code, r.json()["error"]) == (404, "not_found")
    client.post("/api/recommendations/refresh")
    item_id = client.get("/api/recommendations").json()["items"][0]["id"]
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "known"})
    assert r.status_code == 409
    r = client.post(f"/api/recommendations/{item_id}/reason", json={"reason": "bogus"})
    assert r.status_code == 422
