import json
from datetime import date
from pathlib import Path

import pytest

from tvhub.letterboxd import Letterboxd, LbdError, film_url, slug_from_ref
from tvhub.models import LogRequest, StreamOffer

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
    assert slug_from_ref("  the-thing  ") == "the-thing"
    with pytest.raises(ValueError):
        slug_from_ref("The Thing")


def test_film_parses_recorded_output() -> None:
    runner = FakeRunner({"film": (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")})
    info = Letterboxd(runner).film("night-of-the-living-dead")
    assert runner.calls == [["film", "night-of-the-living-dead", "--format", "json"]]
    assert info.slug == "night-of-the-living-dead"
    assert info.title == "Night of the Living Dead"
    assert info.year == 1968
    assert info.director == "George A. Romero"
    assert info.runtime == 96
    assert info.poster_url == "https://letterboxd.com/film/night-of-the-living-dead/image-230/"


def test_film_unexpected_output_raises() -> None:
    runner = FakeRunner({"film": json.dumps({"slug": "x"})})
    with pytest.raises(LbdError) as exc:
        Letterboxd(runner).film("x")
    assert "name" in exc.value.detail


def test_film_invalid_json_raises() -> None:
    with pytest.raises(LbdError):
        Letterboxd(FakeRunner({"film": "Error: nope"})).film("x")


def test_stream_offers_decodes_targets_and_skips_rentals() -> None:
    runner = FakeRunner({"watch": (FIXTURES / "lbd_watch.json").read_text(encoding="utf-8")})
    offers = Letterboxd(runner).stream_offers("example")
    assert runner.calls == [["watch", "https://letterboxd.com/film/example/", "--format", "json"]]
    assert offers == [
        StreamOffer("tubi-tv", "Tubi TV", "https://tubitv.com/movies/675222"),
        StreamOffer(
            "amazon-prime-video",
            "Amazon Prime Video",
            "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
        ),
        StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743"),
        StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701"),
    ]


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
