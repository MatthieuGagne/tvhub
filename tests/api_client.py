"""One shared test client for the API, so the always-on auth gate is exercised everywhere.

Every test that hits an /api/* route must pass the same token (TEST_TOKEN) and send AUTH; a test
that builds the app without a token now gets a 401, which is the behaviour #321 introduces.
"""

from fastapi.testclient import TestClient

from tvhub.api import create_app

TEST_TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TEST_TOKEN}"}


def make_api_client(hub, static_dir=None, **client_kwargs):
    """TestClient over create_app with the suite's token; extra kwargs go to TestClient.

    The AUTH header is a default on the client, so every bare client.get("/api/...") is authorised;
    a caller can still override `headers` to test the unauthenticated path.
    """
    client_kwargs.setdefault("headers", AUTH)
    return TestClient(create_app(hub, static_dir, api_token=TEST_TOKEN), **client_kwargs)
