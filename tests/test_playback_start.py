from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_toutv import StubTouTv
from stub_youtube import StubYouTube
from tvhub import identity, library
from tvhub.errors import Conflict, NotFound
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    FilmTarget,
    RentalTarget,
    TouTvTarget,
    YouTubeTarget,
)
from tvhub.roku import Roku


def make_hub(tmp_path: Path, fake: FakeRoku, mode: str = "direct", services=("tubi", "prime")):
    hub = build_hub(
        tmp_path / "t.db", list(services), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), toutv=StubTouTv(),
        youtube=StubYouTube(), sleep=lambda s: None, roku_mode=mode,
    )
    hub.startup()
    return hub


def seed_film(hub) -> int:
    with hub.database.connect() as conn:
        fid = identity.find_or_create(
            conn, title="Night of the Living Dead", year=1968, tmdb_id=10331,
            letterboxd_slug="night-of-the-living-dead",
        )
    hub.film_detail("tmdb:10331")  # populate the JustWatch deep link
    return fid


def test_start_film_local_launches_creates_session_and_finish_verifies(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake)
    fake.state = "play"
    fid = seed_film(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]
    assert launch.session_id is not None
    assert launch.action is None
    assert launch.finish is not None
    assert hub.session(launch.session_id).launch_check == "pending"
    assert launch.finish() is True
    assert hub.session(launch.session_id).launch_check == "ok"


def test_start_film_remote_returns_action_with_timings(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote")
    fid = seed_film(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    assert fake.calls == []
    assert launch.finish is None
    assert launch.action == {
        "channel_id": "41468",
        "params": {"contentId": "675222", "mediaType": "movie"},
        "post_launch": None,
        "verify_delay_s": VERIFY_DELAY_S,
        "channel_timeout_s": POST_LAUNCH_CHANNEL_TIMEOUT_S,
        "channel_poll_s": POST_LAUNCH_POLL_INTERVAL_S,
        "player_poll_s": POST_LAUNCH_PLAYER_POLL_S,
    }
    assert launch.session_id is not None
    assert hub.session(launch.session_id).launch_check == "pending"


def test_start_toutv_film_remote_creates_session_and_action(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote", services=("toutv",))
    title = hub.toutv_titles("film").items[0]
    launch = hub.start(TouTvTarget("film", title.slug))
    assert launch.session_id is not None
    assert launch.action["params"] == {"contentId": title.slug, "mediaType": "movie"}
    assert launch.action["post_launch"] is None
    assert launch.action["verify_delay_s"] == VERIFY_DELAY_S
    assert fake.calls == []
    assert hub.session(launch.session_id).service_id == "toutv"


def test_start_toutv_series_has_no_session(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, mode="remote", services=("toutv",))
    title = hub.toutv_titles("serie").items[0]
    launch = hub.start(TouTvTarget("serie", title.slug))
    assert launch.session_id is None
    assert launch.action["verify_delay_s"] is None
    assert launch.action["params"] == {"contentId": title.slug, "mediaType": "series"}


def test_start_youtube_local_runs_post_launch_and_has_no_session(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = make_hub(tmp_path, fake, services=("tubi",))
    fake.state = "play"
    launch = hub.start(YouTubeTarget("dQw4w9WgXcQ"))
    assert launch.session_id is None
    assert launch.plan.content_id == "dQw4w9WgXcQ"
    assert launch.finish is not None
    assert launch.finish() is None
    assert ("POST", "/launch/837?contentId=dQw4w9WgXcQ&mediaType=movie") in fake.calls


def test_start_rental_remote_opens_the_store_app_without_keys_or_session(tmp_path: Path) -> None:
    hub = make_hub(tmp_path, FakeRoku(), mode="remote")
    launch = hub.start(RentalTarget("prime", "amzn1.dv.gti.x"))
    assert launch.session_id is None
    assert launch.action["channel_id"] == "13"
    assert launch.action["params"] == {"contentId": "amzn1.dv.gti.x", "mediaType": "movie"}
    assert launch.action["post_launch"] is None
    assert launch.action["verify_delay_s"] is None


def test_start_rejects_unknown_targets(tmp_path: Path) -> None:
    hub = make_hub(tmp_path, FakeRoku())
    with pytest.raises(NotFound):
        hub.start(FilmTarget(999, "tubi", "open"))
    with pytest.raises(Conflict):
        hub.start(FilmTarget(seed_film(hub), "netflix", "open"))
    with pytest.raises(NotFound):
        hub.start(TouTvTarget("film", "nope"))
    with pytest.raises(ValueError):
        hub.start(YouTubeTarget("  "))
    with pytest.raises(Conflict):
        hub.start(RentalTarget("tubi", None))
