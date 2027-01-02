"""The PC's own browser signs in via a loopback session cookie; nothing else may (tvhub #232).

The cookie is minted only for a loopback peer requesting a loopback Host (localhost / 127.0.0.1 /
[::1]) on the configured port, and honoured only for same-origin requests. The cookie value is a
random secret, never TVHUB_API_TOKEN, and it must never leak into responses, logs or test output.
"""

from pathlib import Path

from fastapi.testclient import TestClient

from hubs import build_hub
from tvhub.api import create_app
from tvhub.session import SESSION_COOKIE, load_or_create_secret

PORT = 8765
TOKEN = "test-token"
SECRET = "test-session-secret"

LOOPBACK = ("127.0.0.1", 50000)
LAN = ("192.168.1.50", 50000)


def make_client(
    tmp_path: Path,
    *,
    local_session: bool = True,
    port: int = PORT,
    token: str | None = TOKEN,
    secret: str | None = SECRET,
    base_url: str = f"http://localhost:{PORT}",
    peer: tuple[str, int] = LOOPBACK,
) -> TestClient:
    hub = build_hub(tmp_path / "t.db")
    (tmp_path / "ui").mkdir(exist_ok=True)
    (tmp_path / "ui" / "index.html").write_text("<h1>tvhub</h1>", encoding="utf-8")
    app = create_app(hub, tmp_path / "ui", api_token=token, local_session=local_session, port=port, session_secret=secret)
    return TestClient(app, base_url=base_url, client=peer)


def minted_cookie(client: TestClient) -> str | None:
    """Load `/` and return the value of the minted session cookie, or None."""
    r = client.get("/")
    return r.cookies.get(SESSION_COOKIE)


# --- minting -----------------------------------------------------------------

def test_disabled_mints_no_cookie_and_still_requires_bearer(tmp_path: Path) -> None:
    client = make_client(tmp_path, local_session=False)
    assert minted_cookie(client) is None
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health", headers={"authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_mints_cookie_for_localhost(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert minted_cookie(client) == SECRET


def test_mints_cookie_for_127_0_0_1(tmp_path: Path) -> None:
    client = make_client(tmp_path, base_url=f"http://127.0.0.1:{PORT}")
    assert minted_cookie(client) == SECRET


def test_mints_cookie_for_ipv6_loopback(tmp_path: Path) -> None:
    client = make_client(tmp_path, base_url=f"http://[::1]:{PORT}", peer=("::1", 50000))
    assert minted_cookie(client) == SECRET


def test_cookie_attributes_are_strict_and_httponly(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    set_cookie = client.get("/").headers["set-cookie"].lower()
    assert "httponly" in set_cookie
    assert "samesite=strict" in set_cookie
    assert "path=/" in set_cookie
    assert "domain=" not in set_cookie


def test_non_default_port(tmp_path: Path) -> None:
    client = make_client(tmp_path, port=9999, base_url="http://localhost:9999")
    assert minted_cookie(client) == SECRET
    # same-origin GET on the non-default port is accepted
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_rebinding_host_mints_nothing_and_rejects(tmp_path: Path) -> None:
    client = make_client(tmp_path, base_url=f"http://evil.example:{PORT}")
    assert minted_cookie(client) is None
    # even with a valid cookie value, the foreign Host is rejected
    r = client.get("/api/health", headers={"sec-fetch-site": "same-origin", "cookie": f"{SESSION_COOKIE}={SECRET}"})
    assert r.status_code == 401


def test_lan_peer_mints_nothing(tmp_path: Path) -> None:
    client = make_client(tmp_path, peer=LAN)
    assert minted_cookie(client) is None


def test_no_token_loopback_browser_still_authorized_via_cookie(tmp_path: Path) -> None:
    """#232 / #321: with no token the PC's own loopback browser still signs in via the cookie."""
    client = make_client(tmp_path, token=None)
    assert minted_cookie(client) == SECRET
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_no_token_lan_peer_gets_no_cookie_and_401(tmp_path: Path) -> None:
    """A non-loopback peer cannot mint the cookie, so without a token it is refused."""
    client = make_client(tmp_path, token=None, peer=LAN)
    assert minted_cookie(client) is None
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 401


# --- acceptance ---------------------------------------------------------------

def test_same_origin_get_accepted_via_cookie(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert minted_cookie(client) == SECRET
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 200


def test_cross_site_sec_fetch_site_rejected(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    assert client.get("/api/health", headers={"sec-fetch-site": "same-site"}).status_code == 401
    assert client.get("/api/health", headers={"sec-fetch-site": "cross-site"}).status_code == 401


def test_missing_sec_fetch_site_fails_closed(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    assert client.get("/api/health").status_code == 401


def test_cross_port_origin_rejected_on_write(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    r = client.post(
        "/api/remote/key/Home",
        headers={"sec-fetch-site": "same-origin", "origin": f"http://localhost:3000"},
    )
    assert r.status_code == 401


def test_same_origin_write_accepted_via_cookie(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    r = client.post(
        "/api/remote/key/Home",
        headers={"sec-fetch-site": "same-origin", "origin": f"http://localhost:{PORT}"},
    )
    assert r.status_code == 200


def test_malformed_origin_fails_closed_without_500(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    r = client.post(
        "/api/remote/key/Home",
        headers={"sec-fetch-site": "same-origin", "origin": "http://localhost:8765a"},
    )
    assert r.status_code == 401


def test_malformed_host_port_fails_closed_without_500(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    r = client.get(
        "/api/health",
        headers={"sec-fetch-site": "same-origin", "host": "localhost:8765a", "cookie": f"{SESSION_COOKIE}={SECRET}"},
    )
    assert r.status_code == 401


def test_wrong_cookie_rejected(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    r = client.get(
        "/api/health",
        headers={"sec-fetch-site": "same-origin", "cookie": f"{SESSION_COOKIE}=wrong"},
    )
    assert r.status_code == 401


def test_bearer_alone_still_works(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert client.get("/api/health", headers={"authorization": f"Bearer {TOKEN}"}).status_code == 200


def test_stale_bearer_with_valid_cookie_succeeds(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    minted_cookie(client)
    # a wrong/rotated token still in localStorage must not lock the owner out of a valid local session
    r = client.get(
        "/api/health",
        headers={"authorization": "Bearer wrong-old-token", "sec-fetch-site": "same-origin"},
    )
    assert r.status_code == 200


def test_no_token_or_cookie_is_401(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert client.get("/api/health", headers={"sec-fetch-site": "same-origin"}).status_code == 401


# --- the secret file ----------------------------------------------------------

def test_missing_secret_file_is_created_and_stable(tmp_path: Path) -> None:
    path = tmp_path / "data" / "tvhub.session"
    first = load_or_create_secret(path)
    assert path.read_text(encoding="utf-8").strip() == first
    assert load_or_create_secret(path) == first


def test_split_host_port_handles_non_numeric_port(tmp_path: Path) -> None:
    from tvhub.session import split_host_port

    assert split_host_port("localhost:8765a") == ("localhost", None)
    assert split_host_port("[::1]:8765a") == ("::1", None)
    assert split_host_port("localhost:8765") == ("localhost", 8765)


def test_empty_secret_file_is_regenerated(tmp_path: Path) -> None:
    path = tmp_path / "data" / "tvhub.session"
    path.parent.mkdir(parents=True)
    path.write_text("   \n", encoding="utf-8")
    value = load_or_create_secret(path)
    assert value
    assert path.read_text(encoding="utf-8").strip() == value


def test_restart_keeps_cookie(tmp_path: Path) -> None:
    secret_path = tmp_path / "data" / "tvhub.session"
    secret = load_or_create_secret(secret_path)
    first = make_client(tmp_path, secret=secret)
    cookie = minted_cookie(first)
    assert cookie == secret
    # a "restarted" app reads the same persisted secret and still honours the old cookie
    restarted = make_client(tmp_path, secret=load_or_create_secret(secret_path))
    r = restarted.get("/api/health", headers={"sec-fetch-site": "same-origin", "cookie": f"{SESSION_COOKIE}={cookie}"})
    assert r.status_code == 200


def test_secret_is_not_the_token_and_not_in_responses(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    assert SECRET != TOKEN
    minted_cookie(client)
    # the 401 body names no secret; it must be the generic message
    body = client.get("/api/health").json()
    assert body == {"error": "unauthorized", "detail": "missing or wrong token"}
    assert SECRET not in str(body)


def test_forced_200_not_304_for_cached_index(tmp_path: Path) -> None:
    """A conditional request (the browser revalidating a cached index.html) still gets a full 200 + cookie.

    A future `if-modified-since` would normally 304 the unchanged file; the mint middleware drops the
    conditional headers for the document so the cookie is delivered instead.
    """
    client = make_client(tmp_path)
    r = client.get("/", headers={"if-modified-since": "Wed, 21 Oct 2099 07:28:00 GMT"})
    assert r.status_code == 200
    assert r.cookies.get(SESSION_COOKIE) == SECRET
