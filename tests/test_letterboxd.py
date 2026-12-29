import json
from datetime import date
from pathlib import Path

import pytest

from tvhub.letterboxd import LbdError, Letterboxd, LbdNotFound, film_url
from tvhub.models import LogRequest

FIXTURES = Path(__file__).parent / "fixtures"


class FakeRunner:
    def __init__(self, outputs: dict[str, str] | None = None) -> None:
        self.outputs = outputs or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.outputs.get(args[0], "")


def test_slug_for_tmdb_extracts_from_recorded_page() -> None:
    runner = FakeRunner({"web": (FIXTURES / "lb_tmdb_4808.html").read_text(encoding="utf-8")})
    assert Letterboxd(runner).slug_for_tmdb(4808) == "charade"
    assert runner.calls == [["web", "get", "/tmdb/4808/", "--format", "raw"]]


def test_slug_for_tmdb_not_found() -> None:
    runner = FakeRunner({"web": '<meta property="og:url" content="https://letterboxd.com/tmdb/999/">'})
    with pytest.raises(LbdNotFound):
        Letterboxd(runner).slug_for_tmdb(999)


def test_log_builds_full_command() -> None:
    runner = FakeRunner()
    req = LogRequest(date(2026, 12, 16), rating=4.5, review="Great.", liked=True, rewatch=True, tags=("horror", "classic"))
    Letterboxd(runner).log("the-thing", req)
    assert runner.calls == [[
        "log", film_url("the-thing"), "--date", "2026-12-16",
        "--rating", "4.5", "--review", "Great.", "--tags", "horror,classic", "--rewatch", "--like",
    ]]


def test_log_minimal_dry_run() -> None:
    runner = FakeRunner({"log": '{"method": "POST"}'})
    out = Letterboxd(runner).log("the-thing", LogRequest(date(2026, 12, 16), rating=4.0), dry_run=True)
    assert runner.calls == [["log", film_url("the-thing"), "--date", "2026-12-16", "--rating", "4", "--dry-run"]]
    assert out == '{"method": "POST"}'


def test_edit_entry_runs_helper_with_patch_body() -> None:
    entry = FakeRunner({"edit": '{"status": 200}'})
    req = LogRequest(date(2026, 12, 20), rating=2.5, review="Fine.", liked=True, tags=("horror",))
    assert Letterboxd(FakeRunner(), entry).edit_entry("hVvcyF", "backrooms-2026", req) is True
    cmd, lid, slug, body = entry.calls[0]
    assert (cmd, lid, slug) == ("edit", "hVvcyF", "backrooms-2026")
    assert json.loads(body) == {
        "diaryDetails": {"diaryDate": "2026-12-20", "rewatch": False},
        "rating": 2.5,
        "review": {"text": "Fine.", "containsSpoilers": False},
        "like": True,
        "tags": ["horror"],
    }


def test_edit_entry_sends_null_to_clear_rating_and_review() -> None:
    entry = FakeRunner({"edit": '{"status": 200}'})
    Letterboxd(FakeRunner(), entry).edit_entry("hVvcyF", "backrooms-2026", LogRequest(date(2026, 12, 20)))
    body = json.loads(entry.calls[0][3])
    assert body["rating"] is None
    assert body["review"] is None


def test_delete_entry_reports_gone_and_raises_on_bad_output() -> None:
    assert Letterboxd(FakeRunner(), FakeRunner({"delete": '{"status": 204}'})).delete_entry("x", "s") is True
    assert Letterboxd(FakeRunner(), FakeRunner({"delete": '{"status": 404}'})).delete_entry("x", "s") is False
    with pytest.raises(LbdError):
        Letterboxd(FakeRunner(), FakeRunner({"delete": "Traceback"})).delete_entry("x", "s")


def test_username_reads_whoami_json() -> None:
    runner = FakeRunner({"whoami": '{"signed_in": true, "username": "tester"}'})
    assert Letterboxd(runner).username() == "tester"
    assert runner.calls == [["whoami", "--format", "json"]]


def test_username_rejects_signed_out() -> None:
    runner = FakeRunner({"whoami": '{"signed_in": false, "username": null}'})
    with pytest.raises(LbdError):
        Letterboxd(runner).username()


def test_web_get_returns_raw_page() -> None:
    runner = FakeRunner({"web": "<html></html>"})
    assert Letterboxd(runner).web_get("/tester/films/diary/") == "<html></html>"
    assert runner.calls == [["web", "get", "/tester/films/diary/", "--format", "raw"]]


