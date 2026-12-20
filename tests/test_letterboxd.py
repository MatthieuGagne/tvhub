from datetime import date
from pathlib import Path

import pytest

from tvhub.letterboxd import LbdError, Letterboxd, LbdNotFound, film_url, parse_watchlist_html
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


def test_parse_watchlist_html_reads_slugs() -> None:
    page = (FIXTURES / "lb_watchlist_page.html").read_text(encoding="utf-8")
    slugs = parse_watchlist_html(page)
    assert len(slugs) == 3 and all(slugs)


class PagedRunner(FakeRunner):
    def __init__(self, pages: dict[str, str]) -> None:
        super().__init__()
        self.pages = pages

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.pages.get(args[2], "")


def test_watchlist_pages_until_empty() -> None:
    item = '<div data-item-slug="{}"></div>'
    runner = PagedRunner({
        "/me/watchlist/page/1/": item.format("alien") + item.format("heat"),
        "/me/watchlist/page/2/": item.format("ran"),
        "/me/watchlist/page/3/": "<html>no films</html>",
    })
    assert Letterboxd(runner).watchlist("me") == ["alien", "heat", "ran"]
    assert len(runner.calls) == 3


def test_watchlist_add_and_remove_commands() -> None:
    runner = FakeRunner()
    lb = Letterboxd(runner)
    lb.watchlist_add("alien")
    lb.watchlist_remove("heat")
    assert runner.calls == [
        ["web", "watchlist", "add", film_url("alien")],
        ["web", "watchlist", "remove", film_url("heat")],
    ]
