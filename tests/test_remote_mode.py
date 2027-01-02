import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_toutv import StubTouTv
from test_api import runner, seed_slug
from tvhub.api import create_app
from tvhub.core import Hub
from tvhub.errors import RemoteModeDisabled
from tvhub.letterboxd import Letterboxd
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    FilmTarget,
    TouTvTarget,
)
from tvhub.roku import Roku
from tvhub.schemas import RemoteContext

AUTH = {"Authorization": "Bearer tok"}


def film_id(hub: Hub) -> int:
    """Seeded NOTLD, looked up once so its JustWatch links (and deep links) exist."""
    seed_slug(hub)
    return hub.film_detail("tmdb:10331").film.id


def make_hub(tmp_path: Path, fake: FakeRoku, mode: str, services: list[str] | None = None) -> Hub:
    return build_hub(
        tmp_path / "t.db",
        services or ["tubi"],
        letterboxd=Letterboxd(runner),
        justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport),
        toutv=StubTouTv(),
        sleep=lambda s: None,
        roku_mode=mode,
    )


@pytest.fixture
def remote(tmp_path: Path):
    fake = FakeRoku()
    direct = make_hub(tmp_path, fake, "direct")
    direct.startup()  # resolves channel ids into the shared db, as the PC does
    seed_slug(direct)
    fake.calls.clear()
    hub = make_hub(tmp_path, fake, "remote")
    hub.startup()
    return hub, fake


def test_startup_does_not_contact_roku(remote) -> None:
    _, fake = remote
    assert fake.calls == []


def test_play_returns_action_without_launching(remote) -> None:
    hub, fake = remote
    fid = film_id(hub)
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    action = launch.action
    assert fake.calls == []
    assert action["channel_id"] == "41468"
    assert action["params"] == {
        "contentId": launch.plan.content_id, "mediaType": launch.plan.media_type or "movie"
    }
    assert action["post_launch"] is None
    assert action["verify_delay_s"] == VERIFY_DELAY_S
    assert action["channel_timeout_s"] == POST_LAUNCH_CHANNEL_TIMEOUT_S
    assert action["channel_poll_s"] == POST_LAUNCH_POLL_INTERVAL_S
    assert action["player_poll_s"] == POST_LAUNCH_PLAYER_POLL_S
    assert hub.session(launch.session_id).launch_check == "pending"


def test_open_plan_has_no_params(remote) -> None:
    hub, _ = remote
    launch = hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    assert launch.action["params"] is None


def test_record_launch_check(remote) -> None:
    hub, _ = remote
    fid = film_id(hub)
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    session = hub.record_launch_check(launch.session_id, True, 30, 5400, launch.plan.link_source)
    assert (session.launch_check, session.last_position_s, session.duration_s) == ("ok", 30, 5400)
    failed = hub.start(FilmTarget(fid, "tubi", "open"))
    assert hub.record_launch_check(failed.session_id, False, None, None, None).launch_check == "failed"


def test_record_launch_check_reads_plan_spelled_uppercase(tmp_path: Path) -> None:
    # The live database's play_session.plan column is spelled PLAN (#249): the launch-check answer
    # must not depend on the column's case (#319 AC1).
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, "remote", ["tubi"])
    hub.startup()
    fid = film_id(hub)  # film_id() seeds the slug itself
    with sqlite3.connect(tmp_path / "t.db") as conn:
        conn.execute('ALTER TABLE play_session RENAME COLUMN plan TO "PLAN"')
    # Through the hub: the result and progress are saved and returned.
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    session = hub.record_launch_check(launch.session_id, True, 30, 5400, launch.plan.link_source)
    assert (session.plan, session.launch_check, session.last_position_s, session.duration_s) == (
        "deep_link", "ok", 30, 5400,
    )
    # Through the HTTP route: a fresh session reports ok and the plan is filled in.
    client = TestClient(create_app(hub, api_token="tok"))
    played = client.post(
        f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"}, headers=AUTH
    ).json()
    r = client.post(
        f"/api/sessions/{played['session_id']}/launch-check",
        json={"ok": True, "position_s": 12, "duration_s": 60, "link_source": played["plan"]["link_source"]},
        headers=AUTH,
    )
    assert r.status_code == 200
    assert (r.json()["plan"], r.json()["launch_check"], r.json()["last_position_s"], r.json()["duration_s"]) == (
        "deep_link", "ok", 12, 60,
    )


def test_attach_and_progress_work_in_remote_mode(remote) -> None:
    hub, fake = remote
    session = hub.attach(film_id(hub), "41468")
    assert hub.record_progress(session.id, 30, 5400).last_position_s == 30
    assert fake.calls == []


@pytest.mark.parametrize("call", [
    lambda h: h.press("Home"), lambda h: h.remote_apps(), lambda h: h.app_icon("13"),
    lambda h: h.launch_app("13"), lambda h: h.now_playing(),
])
def test_tv_endpoints_disabled(remote, call) -> None:
    hub, fake = remote
    with pytest.raises(RemoteModeDisabled):
        call(hub)
    assert fake.calls == []


def test_tv_status_is_remote(remote) -> None:
    hub, fake = remote
    assert hub.tv_status() == "remote"
    assert fake.calls == []


def test_remote_context(remote) -> None:
    hub, _ = remote
    hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))
    assert hub.remote_context() == RemoteContext(subscribed_channels=["41468"])


def test_toutv_launch_returns_action(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, "remote", ["toutv"])
    hub.startup()
    title = hub.toutv_titles("film").items[0]
    launch = hub.start(TouTvTarget("film", title.slug))
    assert launch.action["params"] == {"contentId": title.slug, "mediaType": "movie"}
    assert launch.action["post_launch"] is None
    assert launch.action["verify_delay_s"] == VERIFY_DELAY_S
    assert launch.session_id is not None
    assert fake.calls == []


def test_toutv_series_launch_has_no_session(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, "remote", ["toutv"])
    hub.startup()
    title = hub.toutv_titles("serie").items[0]
    launch = hub.start(TouTvTarget("serie", title.slug))
    assert launch.action["params"] == {"contentId": title.slug, "mediaType": "series"}
    assert launch.session_id is None
    assert launch.action["verify_delay_s"] is None
    assert fake.calls == []


def test_direct_mode_still_launches(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, "direct")
    hub.startup()
    hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))
    assert any(path.startswith("/launch/41468") for _, path in fake.calls)


@pytest.fixture
def remote_client(remote):
    hub, fake = remote
    return TestClient(create_app(hub, api_token="tok")), fake


def test_token_required(remote_client) -> None:
    client, _ = remote_client
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.get("/api/health", headers=AUTH).json() == {"tv": "remote", "wakeable": False, "waking": False, "wake_error": None}


def test_no_token_configured_rejects_every_api_route(tmp_path: Path) -> None:
    hub = make_hub(tmp_path, FakeRoku(), "direct")
    hub.startup()
    client = TestClient(create_app(hub))
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"Authorization": "Bearer anything"}).status_code == 401


def test_play_response_has_action(remote_client) -> None:
    client, fake = remote_client
    fid = client.get("/api/films", params={"ref": "tmdb:10331"}, headers=AUTH).json()["film"]["id"]
    body = client.post(f"/api/films/{fid}/play", json={"service_id": "tubi", "kind": "deep_link"}, headers=AUTH).json()
    assert set(body) == {"plan", "session_id", "action"}
    assert body["action"]["channel_id"] == "41468"
    assert body["action"]["verify_delay_s"] == VERIFY_DELAY_S
    assert fake.calls == []
    r = client.post(
        f"/api/sessions/{body['session_id']}/launch-check",
        json={"ok": True, "position_s": 1, "duration_s": 2, "link_source": body["plan"]["link_source"]},
        headers=AUTH,
    )
    assert r.json()["launch_check"] == "ok"


def test_disabled_endpoint_is_409(remote_client) -> None:
    client, _ = remote_client
    r = client.post("/api/remote/key/Home", headers=AUTH)
    assert (r.status_code, r.json()["error"]) == (409, "remote_mode")


def test_remote_context_endpoint(remote_client) -> None:
    client, _ = remote_client
    assert client.get("/api/remote/context", headers=AUTH).json()["subscribed_channels"] == ["41468"]
