"""The local browser session: a cookie the PC's own browser holds so it never needs the Bearer token.

Only `tvhub serve` on the owner's machine (`local_session = true` in config.toml) mints and honours
this cookie. The cookie value is a random secret persisted next to the database, never
`TVHUB_API_TOKEN`, so the real token never leaves the server even in httpOnly form.
"""

import ipaddress
import os
import secrets
from pathlib import Path

SESSION_COOKIE = "tvhub_session"

# The Host names the PC's own browser uses to reach its loopback. The PC's LAN address is
# deliberately excluded: it would let any other device on the LAN mint the cookie.
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def load_or_create_secret(path: Path) -> str:
    """A stable random secret, generated and persisted once; regenerated when missing, empty or unreadable.

    If the file cannot be persisted, the secret still works but lives only for this process, so a
    restart re-mints the cookie.
    """
    try:
        value = path.read_text(encoding="utf-8").strip()
    except OSError:
        value = ""
    if value:
        return value
    secret = secrets.token_urlsafe(32)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # 0600: another local user must not read the cookie secret and forge an authenticated request.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, (secret + "\n").encode("utf-8"))
        finally:
            os.close(fd)
    except OSError:
        pass
    return secret


def is_loopback(host: str | None) -> bool:
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


def is_loopback_host(host: str | None) -> bool:
    """True when a bind host is the PC's own loopback (localhost, 127.0.0.1, ::1).

    Mirrors allowed_hostname's set (LOOPBACK_HOSTS, case-insensitive like split_host_port) so the
    serve gate and the cookie gate agree on exactly which hosts a browser can reach without a token.
    """
    return (host or "").strip().lower() in LOOPBACK_HOSTS


def split_host_port(host_header: str) -> tuple[str, int | None]:
    """Parse a Host header into (lowercased host, port-or-None); handles `[::1]:8765` and `localhost:8765`."""
    host = host_header.strip().lower()
    if host.startswith("["):
        end = host.find("]")
        if end == -1:
            return host, None
        name = host[1:end]
        rest = host[end + 1 :]
        try:
            port = int(rest[1:]) if rest.startswith(":") and rest[1:] else None
        except ValueError:
            port = None
        return name, port
    if host.count(":") == 1:
        name, _, port_str = host.rpartition(":")
        try:
            return name, int(port_str) if port_str else None
        except ValueError:
            return name, None
    return host, None


def allowed_hostname(host_header: str, port: int) -> str | None:
    """The loopback hostname this request is addressed to, or None when it is not the PC's own loopback."""
    name, port_ = split_host_port(host_header)
    if name not in LOOPBACK_HOSTS or port_ != port:
        return None
    return name
