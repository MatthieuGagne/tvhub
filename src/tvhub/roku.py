"""Roku External Control Protocol (ECP) client."""

import socket
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import quote, urlencode, urlsplit

import httpx

from .tls import default_ssl_context

ECP_PORT = 8060
ECP_TIMEOUT_S = 2.0
ECP_LAUNCH_TIMEOUT_S = 10.0  # Checkpoint 7a: a cold-start launch of Prime took >2 s
SSDP_ADDR = ("239.255.255.250", 1900)
SSDP_REQUEST = (
    "M-SEARCH * HTTP/1.1\r\n"
    "Host: 239.255.255.250:1900\r\n"
    'Man: "ssdp:discover"\r\n'
    "ST: roku:ecp\r\n\r\n"
)


# ECP keys the phone remote may send; `Lit_<char>` keys are allowed separately.
REMOTE_KEYS = frozenset({
    "Up", "Down", "Left", "Right", "Select", "Back", "Home", "Info",
    "Rev", "Play", "Fwd", "InstantReplay",
    "VolumeUp", "VolumeDown", "VolumeMute", "Power",
    "Backspace", "Enter",
})


def is_remote_key(key: str) -> bool:
    return key in REMOTE_KEYS or (key.startswith("Lit_") and len(key) == 5)


class RokuError(Exception):
    pass


class RokuUnreachable(RokuError):
    pass


class RokuControlDisabled(RokuError):
    pass


@dataclass(frozen=True)
class App:
    id: str
    name: str


@dataclass(frozen=True)
class MediaState:
    state: str  # e.g. "play", "pause", "buffer", "close", "stop"
    position_s: int | None
    duration_s: int | None


def _ms_to_s(text: str | None) -> int | None:
    if not text:
        return None
    return int(text.split()[0]) // 1000


class Roku:
    def __init__(self, ip: str, transport: httpx.BaseTransport | None = None) -> None:
        self._client = httpx.Client(
            base_url=f"http://{ip}:{ECP_PORT}", timeout=ECP_TIMEOUT_S, transport=transport,
            verify=default_ssl_context(),
            # The Roku drops idle keep-alive connections; httpx would reuse a dead pooled one.
            limits=httpx.Limits(max_keepalive_connections=0),
        )

    def _request(self, method: str, path: str, timeout: float | None = None) -> httpx.Response:
        content = b"" if method == "POST" else None
        try:
            if timeout is None:
                resp = self._client.request(method, path, content=content)
            else:
                resp = self._client.request(method, path, content=content, timeout=timeout)
        except httpx.TransportError as e:
            raise RokuUnreachable(f"{method} {path}: {e}") from e
        if resp.status_code == 403:
            raise RokuControlDisabled(
                "TV refused control: enable Settings > System > Advanced system settings > Control by mobile apps"
            )
        if resp.status_code >= 400:
            raise RokuError(f"{method} {path} -> HTTP {resp.status_code}")
        return resp

    def _xml(self, path: str) -> ET.Element:
        resp = self._request("GET", path)
        try:
            return ET.fromstring(resp.text)
        except ET.ParseError as e:
            raise RokuError(f"GET {path}: invalid XML: {e}") from e

    def keypress(self, key: str) -> None:
        self._request("POST", f"/keypress/{quote(key, safe='')}")

    def launch(self, channel_id: str, params: dict[str, str] | None = None) -> None:
        path = f"/launch/{channel_id}"
        if params:
            path += "?" + urlencode(params)
        self._request("POST", path, timeout=ECP_LAUNCH_TIMEOUT_S)

    def icon(self, app_id: str) -> tuple[bytes, str]:
        """Return (image bytes, content type) for an installed app's icon."""
        resp = self._request("GET", f"/query/icon/{quote(app_id, safe='')}")
        return resp.content, resp.headers.get("content-type", "image/png")

    def apps(self) -> list[App]:
        return [App(a.get("id", ""), (a.text or "").strip()) for a in self._xml("/query/apps").iter("app")]

    def active_app(self) -> App | None:
        app = self._xml("/query/active-app").find("app")
        if app is None or app.get("id") is None or app.get("type") == "home":
            return None
        return App(app.get("id", ""), (app.text or "").strip())

    def media_player(self) -> MediaState:
        root = self._xml("/query/media-player")
        return MediaState(
            state=root.get("state", "none"),
            position_s=_ms_to_s(root.findtext("position")),
            duration_s=_ms_to_s(root.findtext("duration")),
        )

    def device_info(self) -> dict[str, str]:
        return {child.tag: (child.text or "") for child in self._xml("/query/device-info")}


def parse_ssdp_location(response: str) -> str | None:
    for line in response.splitlines():
        name, _, value = line.partition(":")
        if name.strip().lower() == "location":
            return urlsplit(value.strip()).hostname
    return None


def discover(timeout: float = 3.0) -> str | None:
    """Return the IP of the first Roku answering an SSDP search, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP) as sock:
        sock.settimeout(timeout)
        sock.sendto(SSDP_REQUEST.encode(), SSDP_ADDR)
        try:
            data, _ = sock.recvfrom(4096)
        except TimeoutError:
            return None
    return parse_ssdp_location(data.decode(errors="replace"))
