"""Reads don't change user state (CLAUDE.md "Design rules"): every GET route leaves the user's tables as it found them.

A GET may still fill caches: TMDB metadata and misses, streaming offers, embeddings, and the film rows a lookup
creates. Only the tables in USER_STATE hold things the user made or watches change.
"""

from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from fake_embedder import FakeEmbedder
from hubs import build_hub
from stub_tmdb import StubTmdb
from stub_toutv import StubTouTv
from stub_youtube import StubYouTube
from tvhub import identity, library
from tvhub.api import create_app
from tvhub.core import CONTINUE_WATCHING_LIMIT, Hub
from tvhub.deepseek import DeepSeekClient
from tvhub.reco.neighbors import Neighbors

NOW = "2026-12-20T00:00:00+00:00"

USER_STATE = (
    "diary_entry", "play_session", "playlist", "playlist_entry", "seen_film", "seen_session_answer",
    "device", "service", "recommendation_batch", "recommendation_item", "recommendation_exclusion",
    "recommendation_pool", "recommendation_mood", "recommendation_refill",
)

# GET routes that still write, each with the issue that removes the write. Fixing one fails its test
# below until the entry is deleted here.
KNOWN_WRITERS = {
    "/api/sessions/current": 259,  # prunes Continue watching beyond CONTINUE_WATCHING_LIMIT films
    "/api/recommendations": 255,  # claims a batch to surface the next set
}

# Every GET route, with the URL that exercises it against the seeded database.
ROUTES = {
    "/api/health": "/api/health",
    "/api/films": "/api/films?ref=tmdb:10331",
    "/api/films/{film_id}": "/api/films/{film_id}",
    "/api/films/{film_id}/similar": "/api/films/{film_id}/similar",
    "/api/search": "/api/search?q=night",
    "/api/sessions/current": "/api/sessions/current",
    "/api/sessions/{session_id}": "/api/sessions/{session_id}",
    "/api/playlists": "/api/playlists",
    "/api/playlists/{playlist_id}": "/api/playlists/{playlist_id}",
    "/api/diary": "/api/diary",
    "/api/letterboxd/status": "/api/letterboxd/status",
    "/api/recommendations": "/api/recommendations",
    "/api/toutv/titles": "/api/toutv/titles",
    "/api/youtube/search": "/api/youtube/search?q=night",
    "/api/devices": "/api/devices",
    "/api/services": "/api/services",
    "/api/remote/context": "/api/remote/context",
    "/api/remote/apps": "/api/remote/apps",
    "/api/remote/apps/{app_id}/icon": "/api/remote/apps/{app_id}/icon",
    "/api/now-playing": "/api/now-playing",
}


def seeded(tmp_path: Path) -> tuple[Hub, dict[str, object]]:
    """A hub whose data reaches each known write: more unfinished films than Continue watching keeps,
    and an answered recommendation set waiting to be replaced."""
    tmdb = StubTmdb()
    hub = build_hub(
        tmp_path / "t.db", tmdb=tmdb, toutv=StubTouTv(), youtube=StubYouTube(),
        deepseek=DeepSeekClient(api_key=""),  # no refill thread may start
    )
    hub.startup()
    hub.neighbors = Neighbors(hub.database.connect, tmdb, FakeEmbedder)
    with hub.database.connect() as conn:
        film_ids = [
            identity.find_or_create(conn, title=f"Film {n}", year=1968, tmdb_id=10331 + n)
            for n in range(CONTINUE_WATCHING_LIMIT + 1)
        ]
        session_ids = []
        for film_id in film_ids:
            session_id = library.create_session(conn, film_id, "tubi", "deep_link", NOW)
            library.close_session(conn, session_id, "unfinished", NOW)
            session_ids.append(session_id)
        playlist_id = library.create_playlist(conn, "Horror", None)
        batch_id = library.create_recommendation_batch(conn, NOW, "deepseek-chat")
        library.finish_recommendation_batch(conn, batch_id, "ok")
    return hub, {
        "film_id": film_ids[0], "session_id": session_ids[0], "playlist_id": playlist_id, "app_id": "12",
    }


def user_state(hub: Hub) -> dict[str, list[tuple]]:
    with hub.database.connect() as conn:
        return {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY rowid")] for t in USER_STATE}


def test_every_get_route_is_listed(tmp_path: Path) -> None:
    hub, _ = seeded(tmp_path)
    gets = {
        r.path for r in create_app(hub).routes
        if isinstance(r, APIRoute) and "GET" in r.methods and r.path.startswith("/api/")
    }
    assert gets == set(ROUTES), "add new GET routes to ROUTES so this file checks them"


@pytest.mark.parametrize("route", sorted(ROUTES))
def test_get_route_leaves_user_state_alone(tmp_path: Path, route: str) -> None:
    hub, ids = seeded(tmp_path)
    client = TestClient(create_app(hub), raise_server_exceptions=False)
    before = user_state(hub)

    response = client.get(ROUTES[route].format(**ids))

    assert response.status_code != 500, response.text
    changed = sorted(t for t, rows in user_state(hub).items() if rows != before[t])
    if route in KNOWN_WRITERS:
        assert changed, f"GET {route} no longer writes: delete it from KNOWN_WRITERS (#{KNOWN_WRITERS[route]})"
    else:
        assert not changed, f"GET {route} changed {changed}"
