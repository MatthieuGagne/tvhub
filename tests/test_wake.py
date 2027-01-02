"""Wake-on-LAN and the server-side `tv wake`: pure helpers, the Hub flow, and the API (#232)."""

from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from fastapi.testclient import TestClient
from api_client import make_api_client
from tvhub.api import create_app
from tvhub.errors import RemoteModeDisabled
from tvhub.roku import Roku, RokuUnreachable
from tvhub.wake import (
    WOL_PORT,
    WOL_REPEATS,
    mac_from_device_info,
    magic_packet,
    normalize_mac,
    send_wake,
    wake_targets,
)


# --- pure helpers -------------------------------------------------------------

def test_magic_packet_structure() -> None:
    mac = "aa:bb:cc:dd:ee:ff"
    packet = magic_packet(mac)
    assert len(packet) == 102
    assert packet[:6] == b"\xff" * 6
    assert packet[6:12] == bytes.fromhex("aabbccddeeff")
    assert packet[96:102] == bytes.fromhex("aabbccddeeff")


def test_magic_packet_rejects_bad_mac() -> None:
    with pytest.raises(ValueError):
        magic_packet("zz:bb:cc:dd:ee:ff")
    with pytest.raises(ValueError):
        magic_packet("aa:bb:cc")


def test_wake_targets_are_subnet_broadcast_global_and_unicast() -> None:
    assert wake_targets("192.168.1.66") == ["192.168.1.255", "255.255.255.255", "192.168.1.66"]


def test_normalize_mac_accepts_colon_dash_and_bare() -> None:
    assert normalize_mac("AA:BB:CC:DD:EE:FF") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aa-bb-cc-dd-ee-ff") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("aabbccddeeff") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("  aa:bb:cc:dd:ee:ff  ") == "aa:bb:cc:dd:ee:ff"
    assert normalize_mac("nonsense") is None
    assert normalize_mac(None) is None


def test_mac_from_device_info_prefers_active_interface() -> None:
    assert mac_from_device_info({"network-type": "ethernet", "ethernet-mac": "aa:bb:cc:dd:ee:ff", "wifi-mac": "11:22:33:44:55:66"}) == "aa:bb:cc:dd:ee:ff"
    assert mac_from_device_info({"network-type": "wifi", "ethernet-mac": "aa:bb:cc:dd:ee:ff", "wifi-mac": "11:22:33:44:55:66"}) == "11:22:33:44:55:66"
    assert mac_from_device_info({"wifi-mac": "11:22:33:44:55:66"}) == "11:22:33:44:55:66"
    assert mac_from_device_info({"ethernet-mac": "aa:bb:cc:dd:ee:ff"}) == "aa:bb:cc:dd:ee:ff"
    assert mac_from_device_info({}) is None


def test_send_wake_sends_three_rounds_to_each_target() -> None:
    sent: list[tuple[bytes, tuple[str, int]]] = []
    sleeps: list[float] = []

    class Sock:
        def sendto(self, packet, addr):
            sent.append((packet, addr))

    send_wake("aa:bb:cc:dd:ee:ff", "192.168.1.66", sock=Sock(), sleep=sleeps.append)
    targets = ["192.168.1.255", "255.255.255.255", "192.168.1.66"]
    assert [addr for _, addr in sent] == [(t, WOL_PORT) for _ in range(WOL_REPEATS) for t in targets]
    assert all(packet == magic_packet("aa:bb:cc:dd:ee:ff") for packet, _ in sent)
    assert sleeps == [0.3, 0.3]  # a gap before the 2nd and 3rd rounds


# --- the Hub wake flow --------------------------------------------------------

def wake_hub(tmp_path: Path, fake: FakeRoku, *, tv_mac: str | None = None, remote: bool = False, sleeps: list[float]):
    return build_hub(
        tmp_path / "t.db",
        roku=lambda: Roku("10.0.0.5", transport=fake.transport),
        tv_ip="10.0.0.5",
        tv_mac=tv_mac,
        mac_file=tmp_path / "tvhub.tv-mac",
        roku_mode="remote" if remote else "direct",
        sleep=sleeps.append,
    )


def test_wake_turns_on_a_reachable_tv_and_remembers_its_mac(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.network_type = "wifi"
    fake.wifi_mac = "11:22:33:44:55:66"
    sleeps: list[float] = []
    hub = wake_hub(tmp_path, fake, sleeps=sleeps)
    assert hub.begin_wake()
    hub.run_wake()
    assert ("POST", "/keypress/PowerOn") in fake.calls
    assert hub._known_mac() == "11:22:33:44:55:66"


def test_wake_uses_wol_when_unreachable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRoku()
    fake.down = True
    sleeps: list[float] = []
    hub = wake_hub(tmp_path, fake, tv_mac="11:22:33:44:55:66", sleeps=sleeps)
    wol: list[tuple[str, str]] = []

    def fake_send_wake(mac, ip, **kwargs):
        wol.append((mac, ip))
        fake.down = False  # the TV comes back up after WoL

    monkeypatch.setattr("tvhub.core.send_wake", fake_send_wake)
    hub.begin_wake()
    hub.run_wake()
    assert wol == [("11:22:33:44:55:66", "10.0.0.5")]
    assert ("POST", "/keypress/PowerOn") in fake.calls
    assert sleeps == [1.0]  # one poll gap before the TV answered


def test_wake_without_a_known_mac_is_a_clear_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeRoku()
    fake.down = True
    sleeps: list[float] = []
    hub = wake_hub(tmp_path, fake, sleeps=sleeps)
    calls: list[tuple] = []
    monkeypatch.setattr("tvhub.core.send_wake", lambda *a, **k: calls.append(a))
    hub.begin_wake()
    hub.run_wake()  # no MAC and the TV is off: the failure is stored, not raised
    assert "MAC" in (hub.wake_error() or "")
    assert not calls


def test_wake_is_refused_in_remote_mode(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = wake_hub(tmp_path, fake, remote=True, sleeps=[])
    with pytest.raises(RemoteModeDisabled):
        hub.begin_wake()


def test_double_wake_starts_only_one(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = wake_hub(tmp_path, fake, sleeps=[])
    assert hub.begin_wake() is True
    assert hub.begin_wake() is False  # a second click while one is in flight
    assert hub.waking() is True
    hub.run_wake()
    assert hub.waking() is False


def test_tv_wakeable(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = wake_hub(tmp_path, fake, sleeps=sleeps)
    assert hub.tv_wakeable("connected") is True
    assert hub.tv_wakeable("standby") is True  # PowerOn alone is enough, no MAC needed
    assert hub.tv_wakeable("unreachable") is False  # reachable? no; MAC known? no
    hub.tv_mac = "11:22:33:44:55:66"
    assert hub.tv_wakeable("unreachable") is True  # a known MAC makes WoL possible
    remote = wake_hub(tmp_path, FakeRoku(), remote=True, sleeps=[])
    assert remote.tv_wakeable("connected") is False


def test_tv_status_reports_standby_when_screen_off(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.power_mode = "DisplayOff"
    hub = wake_hub(tmp_path, fake, sleeps=[])
    assert hub.tv_status() == "standby"
    fake.power_mode = "PowerOn"
    assert hub.tv_status() == "connected"


def test_mac_learned_on_status_makes_unreachable_tv_wakeable(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.network_type = "wifi"
    fake.wifi_mac = "11:22:33:44:55:66"
    hub = wake_hub(tmp_path, fake, sleeps=[])
    assert hub.tv_status() == "connected"  # seen on: learns and remembers the MAC
    fake.down = True
    assert hub.tv_status() == "unreachable"
    assert hub._known_mac() == "11:22:33:44:55:66"  # with no config tv_mac
    assert hub.tv_wakeable("unreachable") is True


def test_saved_mac_is_ignored_for_a_different_tv_ip(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = wake_hub(tmp_path, fake, sleeps=[])
    (tmp_path / "tvhub.tv-mac").write_text('{"ip": "10.0.0.9", "mac": "aa:bb:cc:dd:ee:ff"}', encoding="utf-8")
    assert hub._known_mac() is None  # the MAC belongs to another IP


def test_failed_wake_surfaces_error(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.down = True
    hub = wake_hub(tmp_path, fake, sleeps=[])
    hub.begin_wake()
    hub.run_wake()  # no MAC and the TV is off: fails with a clear error
    assert hub.wake_error() == (
        "TV's MAC address is unknown: turn it on once with its remote while it answers, "
        "or set tv_mac in config.toml"
    )


# --- the API ------------------------------------------------------------------

def wake_client(tmp_path: Path, fake: FakeRoku, *, remote: bool = False) -> TestClient:
    hub = build_hub(
        tmp_path / "t.db",
        roku=lambda: Roku("10.0.0.5", transport=fake.transport),
        tv_ip="10.0.0.5",
        mac_file=tmp_path / "tvhub.tv-mac",
        roku_mode="remote" if remote else "direct",
        sleep=lambda s: None,
    )
    return make_api_client(hub)


def test_wake_endpoint_returns_started(tmp_path: Path) -> None:
    client = wake_client(tmp_path, FakeRoku())
    r = client.post("/api/tv/wake")
    assert r.status_code == 200
    assert r.json() == {"waking": True}


def test_wake_endpoint_refused_in_remote_mode(tmp_path: Path) -> None:
    client = wake_client(tmp_path, FakeRoku(), remote=True)
    assert client.post("/api/tv/wake").status_code == 409


def test_health_reports_wakeable_and_waking(tmp_path: Path) -> None:
    client = wake_client(tmp_path, FakeRoku())
    body = client.get("/api/health").json()
    assert body == {"tv": "connected", "wakeable": True, "waking": False, "wake_error": None}
