import sqlite3
import typing
from datetime import date

import pytest
from fastapi import Response
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from hubs import build_hub
from tvhub import identity
from api_client import make_api_client
from tvhub.api import create_app
from tvhub.models import LogRequest
from tvhub.schemas import DiaryEntry, FeedbackResult, Film, Session


def _row(**values) -> sqlite3.Row:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    cols = ", ".join(f"? AS {k}" for k in values)
    return conn.execute(f"SELECT {cols}", tuple(values.values())).fetchone()


DIARY = dict(
    id=1, film_id=2, watched_date="2026-12-01", rating=None, liked=1, rewatch=0, review_text=None,
    tags=None, origin="app", lb_sync_state="pending", lb_error=None, title="Arrival", year=2016,
    letterboxd_slug=None, poster_url=None,
)


def test_from_row_turns_sqlite_ints_into_bools():
    entry = DiaryEntry.from_row(_row(**DIARY))
    assert entry.liked is True and entry.rewatch is False


def test_from_row_keeps_null_slug_as_none():
    assert DiaryEntry.from_row(_row(**DIARY)).letterboxd_slug is None


def test_from_row_ignores_columns_the_model_does_not_declare():
    entry = DiaryEntry.from_row(_row(**DIARY, lb_claimed_at="x"))
    assert "lb_claimed_at" not in entry.model_dump()


def test_diary_route_sends_real_booleans(tmp_path):
    hub = build_hub(tmp_path / "t.db")
    hub.startup()
    with hub.database.connect() as conn:
        fid = identity.find_or_create(conn, title="Arrival", year=2016, tmdb_id=329865)
    hub.log_film(fid, LogRequest(watched_date=date(2026, 12, 1), rating=None,
                                 review=None, liked=True, rewatch=False, tags=()))
    item = make_api_client(hub).get("/api/diary").json()["items"][0]
    assert item["liked"] is True and item["rewatch"] is False



def test_film_slug_is_nullable():
    film = Film.from_row(_row(id=1, title="X", year=None, poster_url=None, runtime=None, director=None,
                              tmdb_id=None, justwatch_id=None, letterboxd_slug=None))
    assert film.letterboxd_slug is None


SESSION = dict(
    id=1, film_id=2, service_id=None, plan="open", status="playing", started_at="t", last_position_s=None,
    duration_s=None, launch_check="pending", diary_entry_id=None, manual=1, title="X", poster_url=None,
    backdrop_url=None, year=None, runtime=None, channel_id=None,
)


def test_session_manual_is_bool():
    assert Session.from_row(_row(**SESSION)).manual is True


def test_playlists_route_sends_source_and_remove_when_watched(tmp_path):
    hub = build_hub(tmp_path / "t.db")
    hub.startup()
    hub.create_playlist("Later", None)
    items = make_api_client(hub).get("/api/playlists").json()
    later = next(item for item in items if item["name"] == "Later")
    assert later["source"] == "local" and later["remove_when_watched"] is False


def _typed(model) -> bool:
    args = typing.get_args(model)
    target = args[0] if args else model
    return isinstance(target, type) and issubclass(target, BaseModel)


def test_every_json_route_declares_a_response_model(tmp_path):
    app = create_app(build_hub(tmp_path / "t.db"))
    untyped = [f"{sorted(r.methods)} {r.path}" for r in app.routes
               if isinstance(r, APIRoute) and r.endpoint.__annotations__.get("return") is not Response
               and not _typed(r.response_model)]
    assert untyped == []


def test_feedback_result_rejects_an_unknown_sync_state():
    with pytest.raises(ValidationError):
        FeedbackResult(item=None, diary_entry_id=1, lb_sync_state="bogus")
