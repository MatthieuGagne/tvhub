"""In-process fake of the Roku ECP HTTP API, for httpx.MockTransport."""

from urllib.parse import unquote
from xml.sax.saxutils import escape

import httpx


class FakeRoku:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []  # (method, path with query)
        self.apps: list[tuple[str, str]] = [
            ("41468", "Tubi - Free Movies & TV"),
            ("13", "Prime Video"),
            ("99999", "Crave"),
        ]
        self.active: tuple[str, str] | None = None  # (id, name); None = home screen
        self.active_on_launch = True  # False: the app appears only when the test sets `active`
        self.media_errors = 0  # number of next /query/media-player calls that fail with ConnectError
        self.state = "close"
        self.position_ms: int | None = None
        self.duration_ms: int | None = None
        self.forbid_control = False  # keypress/launch return 403
        self.down = False  # every request raises ConnectError
        # Device-info fields the wake path reads; absent unless a test sets them.
        self.power_mode: str | None = None
        self.network_type: str | None = None
        self.wifi_mac: str | None = None
        self.ethernet_mac: str | None = None

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("unreachable", request=request)
        path = unquote(request.url.raw_path.decode())
        self.calls.append((request.method, path))
        route = request.url.path
        if request.method == "POST":
            if self.forbid_control:
                return httpx.Response(403)
            if route.startswith("/launch/") and self.active_on_launch:
                app_id = route.removeprefix("/launch/")
                name = dict(self.apps).get(app_id, "Unknown")
                self.active = (app_id, name)
            return httpx.Response(200)
        if route == "/query/apps":
            body = "".join(f'<app id="{i}" type="appl" version="1.0">{escape(n)}</app>' for i, n in self.apps)
            return httpx.Response(200, text=f"<apps>{body}</apps>")
        if route == "/query/active-app":
            inner = "<app>Roku</app>" if self.active is None else f'<app id="{self.active[0]}">{escape(self.active[1])}</app>'
            return httpx.Response(200, text=f"<active-app>{inner}</active-app>")
        if route == "/query/media-player":
            if self.media_errors > 0:
                self.media_errors -= 1
                raise httpx.ConnectError("transient media-player failure", request=request)
            parts = [f'<player error="false" state="{self.state}">']
            if self.position_ms is not None:
                parts.append(f"<position>{self.position_ms} ms</position>")
            if self.duration_ms is not None:
                parts.append(f"<duration>{self.duration_ms} ms</duration>")
            parts.append("</player>")
            return httpx.Response(200, text="".join(parts))
        if route.startswith("/query/icon/"):
            if route.removeprefix("/query/icon/") not in dict(self.apps):
                return httpx.Response(404)
            return httpx.Response(200, content=b"\x89PNG", headers={"content-type": "image/png"})
        if route == "/query/device-info":
            parts = ["<model-name>Sharp Roku TV</model-name>", "<software-version>14.1.4</software-version>"]
            for key, attr in (
                ("power-mode", self.power_mode),
                ("network-type", self.network_type),
                ("wifi-mac", self.wifi_mac),
                ("ethernet-mac", self.ethernet_mac),
            ):
                if attr is not None:
                    parts.append(f"<{key}>{escape(attr)}</{key}>")
            return httpx.Response(200, text=f"<device-info>{''.join(parts)}</device-info>")
        return httpx.Response(404)
