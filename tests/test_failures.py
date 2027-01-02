import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ValidationError

from tvhub import cli
from tvhub.api import create_app
from tvhub.db import MigrationError
from tvhub.deepseek import DeepSeekError, DeepSeekMissing
from tvhub.errors import Conflict, DbUnreachable, NotFound, RemoteModeDisabled, SandboxNotSynced, SyncDisabled
from tvhub.failures import CATALOGUE
from tvhub.justwatch import JustWatchError
from tvhub.letterboxd import LbdError, LbdMissing
from tvhub.roku import RokuControlDisabled, RokuError, RokuUnreachable
from tvhub.tmdb import TmdbError, TmdbNotFound, TmdbUnavailable
from tvhub.toutv import TouTvError
from tvhub.youtube import YouTubeError

API_TS = Path(__file__).parents[1] / "frontend" / "src" / "lib" / "api.ts"

# The wire contract the app depends on: exception → (status, code).
HTTP = [
    (DbUnreachable, 503, "db_unreachable"),
    (RokuControlDisabled, 503, "tv_control_disabled"),
    (RokuUnreachable, 503, "tv_unreachable"),
    (RokuError, 502, "tv_unreachable"),
    (DeepSeekMissing, 503, "deepseek_unavailable"),
    (DeepSeekError, 502, "deepseek_error"),
    (LbdMissing, 503, "letterboxd_unavailable"),
    (LbdError, 502, "letterboxd_error"),
    (JustWatchError, 502, "justwatch_error"),
    (TmdbNotFound, 404, "not_found"),
    (TmdbUnavailable, 503, "tmdb_unavailable"),
    (TmdbError, 502, "tmdb_error"),
    (TouTvError, 502, "toutv_error"),
    (YouTubeError, 502, "youtube_error"),
    (SyncDisabled, 409, "sync_disabled"),
    (RemoteModeDisabled, 409, "remote_mode"),
    (NotFound, 404, "not_found"),
    (Conflict, 409, "conflict"),
    (ValueError, 400, "bad_request"),
    (ValidationError, 500, "server_error"),
]


def _sample(exc_type: type[Exception]) -> Exception:
    if exc_type is ValidationError:
        class _Model(BaseModel):
            x: int

        try:
            _Model.model_validate({"x": "nope"})
        except ValidationError as e:
            return e
        raise AssertionError("unreachable")
    try:
        return exc_type("boom")
    except TypeError:
        return exc_type("cmd", "boom")


class _RaisingHub:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def defer_to(self, _):
        from contextlib import nullcontext

        return nullcontext()

    def tv_status(self):
        raise self.exc


@pytest.mark.parametrize(("exc_type", "status", "code"), HTTP, ids=lambda v: getattr(v, "__name__", str(v)))
def test_http_maps_each_error(exc_type, status, code) -> None:
    client = TestClient(create_app(_RaisingHub(_sample(exc_type))))  # type: ignore[arg-type]
    r = client.get("/api/health")
    assert r.status_code == status
    assert r.json()["error"] == code
    assert r.json()["detail"]


def test_internal_validation_error_is_500_not_bad_request(caplog) -> None:
    # A pydantic ValidationError raised while *building* an answer is a server bug, not a client
    # error: it must map to 500 "server_error", never 400 "bad_request" (#319 R3).
    class _Model(BaseModel):
        x: int

    class _RaisesValidation:
        def defer_to(self, _):
            from contextlib import nullcontext

            return nullcontext()

        def tv_status(self):
            raise _Model.model_validate({"x": "not-an-int"})

    client = TestClient(create_app(_RaisesValidation()))  # type: ignore[arg-type]
    r = client.get("/api/health")
    assert r.status_code == 500
    assert r.json()["error"] == "server_error"
    assert r.json()["detail"]
    # the details are logged server-side for diagnosis
    assert "server_error" in caplog.text


@pytest.mark.parametrize("exc_type", list(CATALOGUE), ids=lambda t: t.__name__)
def test_cli_reports_each_error_in_one_line(exc_type, monkeypatch, capsys) -> None:
    exc = _sample(exc_type)

    def boom(*_):
        raise exc

    monkeypatch.setattr(cli, "load_config", lambda _: None)
    command = cli.COMMANDS[0]
    monkeypatch.setattr(cli, "COMMANDS", [command])
    with monkeypatch.context() as m:
        m.setattr(command, "register", lambda sub: sub.add_parser("x").set_defaults(func=boom))
        with pytest.raises(SystemExit) as exit_:
            cli.main(["x"])
    assert exit_.value.code == 1
    assert capsys.readouterr().err == f"error: {exc}\n"


def test_cli_only_errors_are_catalogued() -> None:
    assert {exc for exc, http in CATALOGUE.items() if http is None} == {SandboxNotSynced, MigrationError}


def test_http_table_covers_the_catalogue() -> None:
    assert {exc for exc, _, _ in HTTP} == {exc for exc, http in CATALOGUE.items() if http is not None}
    assert {(exc, *http) for exc, http in CATALOGUE.items() if http is not None} == set(HTTP)


def test_every_http_code_has_a_frontend_message() -> None:
    body = re.search(r"export const MESSAGES[^{]*\{(.*?)\n\};", API_TS.read_text(encoding="utf-8"), re.S)
    assert body, "MESSAGES not found in api.ts"
    keys = set(re.findall(r"^\s*(\w+):", body.group(1), re.M))
    codes = {http[1] for http in CATALOGUE.values() if http is not None}
    assert codes - keys == set()
