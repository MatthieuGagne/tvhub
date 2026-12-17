import json
from datetime import date
from pathlib import Path

import pytest

from tvhub.letterboxd import Letterboxd, LbdError, LbdNotFound, film_url, slug_from_ref
from tvhub.models import LogRequest

FIXTURES = Path(__file__).parent / "fixtures"


class FakeRunner:
    def __init__(self, outputs: dict[str, str] | None = None) -> None:
        self.outputs = outputs or {}
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        return self.outputs.get(args[0], "")


def test_slug_from_ref() -> None:
    assert slug_from_ref("https://letterboxd.com/film/night-of-the-living-dead/") == "night-of-the-living-dead"
    assert slug_from_ref("letterboxd.com/film/drive-2011") == "drive-2011"
    assert slug_from_ref("Letterboxd.com/film/Charade/") == "charade"
    assert slug_from_ref("HTTPS://LETTERBOXD.COM/film/charade/") == "charade"
    assert slug_from_ref("  the-thing  ") == "the-thing"
    with pytest.raises(ValueError):
        slug_from_ref("The Thing")


PAGE_HTML = '<body class="film backdropped" data-tmdb-id="10331" data-tmdb-type="movie">'


def film_runner(film_json: str, page: str = PAGE_HTML) -> FakeRunner:
    return FakeRunner({"film": film_json, "web": page})


def test_film_parses_recorded_output_and_tmdb_id() -> None:
    runner = film_runner((FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8"))
    info = Letterboxd(runner).film("night-of-the-living-dead")
    assert runner.calls == [
        ["film", "night-of-the-living-dead", "--format", "json"],
        ["web", "get", "/film/night-of-the-living-dead/", "--format", "raw"],
    ]
    assert info.slug == "night-of-the-living-dead"
    assert info.title == "Night of the Living Dead"
    assert info.year == 1968
    assert info.director == "George A. Romero"
    assert info.runtime == 96
    assert info.poster_url == "https://letterboxd.com/film/night-of-the-living-dead/image-230/"
    assert info.tmdb_id == 10331


def test_film_without_tmdb_id_on_page() -> None:
    runner = film_runner((FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8"), page="<body>")
    assert Letterboxd(runner).film("night-of-the-living-dead").tmdb_id is None


def test_unknown_film_raises_not_found() -> None:
    # Observed for the non-existent slug charade-1963: lbd returns placeholders instead of failing.
    placeholder = json.dumps({"name": "Charade 1963", "year": None, "slug": "charade-1963", "uid": None,
                              "lid": None, "directors": [], "raw_json": {}})
    runner = film_runner(placeholder)
    with pytest.raises(LbdNotFound):
        Letterboxd(runner).film("charade-1963")
    assert runner.calls == [["film", "charade-1963", "--format", "json"]]


def test_film_unexpected_output_raises() -> None:
    runner = film_runner(json.dumps({"slug": "x", "uid": "film:1"}))
    with pytest.raises(LbdError) as exc:
        Letterboxd(runner).film("x")
    assert "name" in exc.value.detail


def test_film_invalid_json_raises() -> None:
    with pytest.raises(LbdError):
        Letterboxd(film_runner("Error: nope")).film("x")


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
