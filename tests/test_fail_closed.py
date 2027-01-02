"""Fail closed without an API token (tvhub #321).

The token rule is one place (normalize_api_token); serve refuses a non-loopback host without one;
create_app always installs the gate. The PC's own loopback browser still works with no token (#232).
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from hubs import build_hub
from tvhub.api import create_app
from tvhub.cli.serve import _check_listen_host
from tvhub.config import normalize_api_token
from tvhub.session import is_loopback_host


# --- the one rule -----------------------------------------------------------------

@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("\t\n", None),
        ("tok", "tok"),
        ("  tok  ", "tok"),
    ],
)
def test_normalize_api_token(raw, expected) -> None:
    assert normalize_api_token(raw) == expected


@pytest.mark.parametrize(
    ("host", "loopback"),
    [
        ("127.0.0.1", True),
        ("localhost", True),
        ("Localhost", True),
        (" 127.0.0.1 ", True),
        ("::1", True),
        ("0.0.0.0", False),
        ("192.168.1.5", False),
        ("127.0.0.2", False),
        ("127.0.1.1", False),
        ("", False),
        (None, False),
    ],
)
def test_is_loopback_host(host, loopback) -> None:
    assert is_loopback_host(host) is loopback


# --- serve refuses a non-loopback host without a token ----------------------------

def test_check_listen_host_refuses_non_loopback_without_token() -> None:
    with pytest.raises(ValueError):
        _check_listen_host("0.0.0.0", None)


def test_check_listen_host_refuses_non_loopback_with_blank_token() -> None:
    with pytest.raises(ValueError):
        _check_listen_host("0.0.0.0", "   ")


def test_check_listen_host_allows_loopback_without_token() -> None:
    _check_listen_host("127.0.0.1", None)
    _check_listen_host("localhost", None)


def test_check_listen_host_allows_non_loopback_with_token() -> None:
    _check_listen_host("0.0.0.0", "tok")


# --- the gate is always installed in create_app -----------------------------------

def test_no_token_rejects_api_and_keeps_docs_public(tmp_path: Path) -> None:
    hub = build_hub(tmp_path / "t.db")
    hub.startup()
    client = TestClient(create_app(hub))
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/diary").status_code == 401
    # The owner chose to keep the schema pages public: they carry no data or actions.
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200
    assert client.get("/redoc").status_code == 200
