import httpx
import pytest

from fake_roku import FakeRoku
from tvhub.roku import (
    App,
    MediaState,
    Roku,
    RokuControlDisabled,
    RokuUnreachable,
    parse_ssdp_location,
)


@pytest.fixture
def fake() -> FakeRoku:
    return FakeRoku()


@pytest.fixture
def roku(fake: FakeRoku) -> Roku:
    return Roku("10.0.0.5", transport=fake.transport)


def test_keypress_posts(roku: Roku, fake: FakeRoku) -> None:
    roku.keypress("Select")
    assert fake.calls == [("POST", "/keypress/Select")]


def test_launch_with_params(roku: Roku, fake: FakeRoku) -> None:
    roku.launch("41468", {"contentId": "675222", "mediaType": "movie"})
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]


def test_launch_without_params(roku: Roku, fake: FakeRoku) -> None:
    roku.launch("13")
    assert fake.calls == [("POST", "/launch/13")]


def test_client_disables_keepalive() -> None:
    roku = Roku("10.0.0.5")
    try:
        assert roku._client._transport._pool._max_keepalive_connections == 0
    finally:
        roku._client.close()


def test_launch_uses_longer_timeout_than_other_calls() -> None:
    timeouts: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(200)

    roku = Roku("10.0.0.5", transport=httpx.MockTransport(handler))
    roku.launch("13")
    roku.keypress("Select")
    assert timeouts == [10.0, 2.0]


def test_apps(roku: Roku) -> None:
    assert App("13", "Prime Video") in roku.apps()


def test_active_app_home_is_none(roku: Roku) -> None:
    assert roku.active_app() is None


def test_active_app_home_payload_with_id_is_none() -> None:
    payload = (
        '<active-app>\n'
        '\t<app id="562859" type="home" version="26.40.12" ui-location="home">Roku Dynamic Menu</app>\n'
        '</active-app>'
    )
    roku = Roku("10.0.0.5", transport=httpx.MockTransport(lambda request: httpx.Response(200, text=payload)))
    assert roku.active_app() is None


def test_active_app_after_launch(roku: Roku) -> None:
    roku.launch("13")
    assert roku.active_app() == App("13", "Prime Video")


def test_media_player_parses_ms_to_seconds(roku: Roku, fake: FakeRoku) -> None:
    fake.state, fake.position_ms, fake.duration_ms = "play", 61_500, 5_400_000
    assert roku.media_player() == MediaState("play", 61, 5400)


def test_media_player_without_position(roku: Roku) -> None:
    assert roku.media_player() == MediaState("close", None, None)


def test_device_info(roku: Roku) -> None:
    assert roku.device_info()["model-name"] == "Sharp Roku TV"


def test_403_is_control_disabled(roku: Roku, fake: FakeRoku) -> None:
    fake.forbid_control = True
    with pytest.raises(RokuControlDisabled):
        roku.keypress("Home")


def test_connect_error_is_unreachable(roku: Roku, fake: FakeRoku) -> None:
    fake.down = True
    with pytest.raises(RokuUnreachable):
        roku.device_info()


def test_parse_ssdp_location() -> None:
    resp = "HTTP/1.1 200 OK\r\nCache-Control: max-age=3600\r\nST: roku:ecp\r\nLOCATION: http://192.168.1.42:8060/\r\n\r\n"
    assert parse_ssdp_location(resp) == "192.168.1.42"
    assert parse_ssdp_location("HTTP/1.1 200 OK\r\n\r\n") is None
