"""Wake-on-LAN and the magic packet, mirroring the phone's `frontend/src/lib/wol.ts`.

`send_wake` copies the phone's targets and repeat behaviour: the home LAN is a /24, so it broadcasts
to the subnet's .255, to 255.255.255.255, and unicasts to the TV itself (in case broadcast is
filtered), three rounds over UDP port 9. The unicast and directed broadcast are routed by the OS to
the interface on the TV's subnet, so a Windows PC with several adapters sends them out the right one.
"""

import re
import socket
import time
from collections.abc import Callable
from typing import Any

WOL_PORT = 9
WOL_REPEATS = 3
WOL_REPEAT_GAP_S = 0.3

# The real TV answered ~8 s after WoL (#71); give it the phone's budget.
WAKE_TIMEOUT_S = 15.0
WAKE_POLL_S = 1.0

_MAC = re.compile(
    r"^([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})[:-]?([0-9a-f]{2})$",
    re.IGNORECASE,
)


def normalize_mac(raw: str | None) -> str | None:
    match = _MAC.match((raw or "").strip())
    if not match:
        return None
    return ":".join(match.groups()).lower()


def magic_packet(mac: str) -> bytes:
    """Six 0xFF bytes followed by the MAC sixteen times (the standard magic packet)."""
    try:
        octets = bytes(int(h, 16) for h in mac.split(":"))
    except ValueError as e:
        raise ValueError(f"bad MAC address: {mac!r}") from e
    if len(octets) != 6:
        raise ValueError(f"bad MAC address: {mac!r}")
    return b"\xff" * 6 + octets * 16


def wake_targets(ip: str) -> list[str]:
    """Broadcast to the /24 subnet and the global broadcast, plus the TV itself (see wol.ts)."""
    return [f"{ip.rsplit('.', 1)[0]}.255", "255.255.255.255", ip]


def mac_from_device_info(info: dict[str, str]) -> str | None:
    """The MAC of the interface the TV is using (`network-type`), else whichever one is reported."""
    active = "ethernet-mac" if info.get("network-type") == "ethernet" else "wifi-mac"
    return normalize_mac(info.get(active)) or normalize_mac(info.get("wifi-mac")) or normalize_mac(info.get("ethernet-mac"))


def send_wake(
    mac: str,
    ip: str,
    *,
    sock: Any | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """A few rounds of the magic packet, UDP being lossy. `sock` is injected in tests."""
    packet = magic_packet(mac)
    targets = wake_targets(ip)
    own = sock is None
    if own:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    try:
        for i in range(WOL_REPEATS):
            if i:
                sleep(WOL_REPEAT_GAP_S)
            for target in targets:
                sock.sendto(packet, (target, WOL_PORT))
    finally:
        if own:
            sock.close()
