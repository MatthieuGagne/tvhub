import io
import zipfile

import httpx
import pytest

from tvhub import importer
from tvhub.importer import (
    DiaryPlan,
    ExportFormatError,
    ExportNetworkError,
    FilmStub,
    PlaylistPlan,
    parse_export,
    resolve_slug,
    slug_from_location,
)

DIARY_HEADER = "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Tags,Watched Date\n"
REVIEWS_HEADER = "Date,Name,Year,Letterboxd URI,Rating,Rewatch,Review,Tags,Watched Date\n"
FILM_HEADER = "Date,Name,Year,Letterboxd URI\n"
RATINGS_HEADER = "Date,Name,Year,Letterboxd URI,Rating\n"

FILES = {
    "profile.csv": (
        "Date Joined,Username,Given Name,Family Name,Email Address,Location,Website,Bio,Pronoun,Favorite Films\n"
        "2019-06-03,MatthieuG,Matthieu,Gagné,,,,,He / his,\n"
    ),
    "watchlist.csv": FILM_HEADER + "2026-01-01,Heat,1995,https://boxd.it/w1\n",
    "diary.csv": DIARY_HEADER
    + "2019-06-03,Glass,2019,https://boxd.it/d1,4,,,2019-05-23\n"
    + "2019-06-04,Heat,1995,https://boxd.it/d2,4.5,Yes,heist,2019-06-01\n",
    "reviews.csv": REVIEWS_HEADER
    + '2019-06-03,Glass,2019,https://boxd.it/d1,4,,"Great film, really",noir,2019-05-23\n',
    "ratings.csv": RATINGS_HEADER
    + "2019-06-03,Casablanca,1942,https://boxd.it/w2,5\n"
    + "2019-06-03,Glass,2019,https://boxd.it/f_glass,3\n",
    "watched.csv": FILM_HEADER
    + "2019-06-03,Glass,2019,https://boxd.it/f_glass\n"
    + "2019-06-03,Casablanca,1942,https://boxd.it/w2\n"
    + "2019-06-05,Dune,2021,https://boxd.it/w3\n",
    "comments.csv": "Date,Content,Comment\n",
    "lists/a-first.csv": (
        "Letterboxd list export v7\n"
        "Date,Name,Tags,URL,Description\n"
        '2019-06-03,A First,tag,"https://boxd.it/listA","First list"\n'
        "\n"
        "Position,Name,Year,URL,Description\n"
        "1,Casablanca,1942,https://boxd.it/w2,\n"
        "2,Dune,2021,https://boxd.it/w3,\n"
    ),
    "lists/z-last.csv": (
        "Letterboxd list export v7\n"
        "Date,Name,Tags,URL,Description\n"
        "2019-06-03,Z Last,,\"https://boxd.it/listZ\",\n"
        "\n"
        "Position,Name,Year,URL,Description\n"
        "1,Heat,1995,https://boxd.it/w1,\n"
        "2,Glass,2019,https://boxd.it/f_glass,\n"
        "3,Heat,1995,https://boxd.it/w1,\n"
    ),
    "deleted/diary.csv": DIARY_HEADER + "2020-01-01,Deleted Film,2020,https://boxd.it/deleted,5,,,2020-01-01\n",
    "likes/films.csv": FILM_HEADER
    + "2020-01-01,Heat,1995,https://boxd.it/w1\n"
    + "2020-01-01,Casablanca,1942,https://boxd.it/w2\n"
    + "2020-01-01,Liked Film,2020,https://boxd.it/liked\n",
}

LOCATIONS = {
    "https://boxd.it/d1": "https://letterboxd.com/matthieug/film/glass-2019/",
    "https://boxd.it/d2": "https://letterboxd.com/film/heat/",
    "https://boxd.it/w1": "https://letterboxd.com/film/heat/",
    "https://boxd.it/w2": "https://letterboxd.com/film/casablanca/",
    "https://boxd.it/w3": "https://letterboxd.com/film/dune-2021/",
    "https://boxd.it/f_glass": "https://letterboxd.com/film/glass-2019/",
}


def make_zip(files: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in (files if files is not None else FILES).items():
            zf.writestr(name, text)
    return buf.getvalue()


class Resolver:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, uri: str) -> str:
        self.calls.append(uri)
        if uri not in LOCATIONS:
            raise ExportNetworkError(f"could not resolve {uri}")
        return slug_from_location(LOCATIONS[uri]) or ""


def test_slug_from_location() -> None:
    assert slug_from_location("https://letterboxd.com/film/glass-2019/") == "glass-2019"
    assert slug_from_location("https://letterboxd.com/matthieug/film/glass-2019/") == "glass-2019"
    assert slug_from_location("https://letterboxd.com/") is None


def test_parse_export_builds_films_playlists_and_diary() -> None:
    resolver = Resolver()
    plan = parse_export(make_zip(), resolver=resolver)

    assert set(plan.films) == {
        FilmStub("glass-2019", "Glass", 2019),
        FilmStub("heat", "Heat", 1995),
        FilmStub("casablanca", "Casablanca", 1942),
        FilmStub("dune-2021", "Dune", 2021),
    }
    assert plan.playlists == (
        PlaylistPlan("Watchlist", None, "https://letterboxd.com/MatthieuG/watchlist/", ("heat",)),
        PlaylistPlan("A First", "First list", "https://boxd.it/listA", ("casablanca", "dune-2021")),
        PlaylistPlan("Z Last", "", "https://boxd.it/listZ", ("heat", "glass-2019")),
    )
    assert plan.diary == (
        DiaryPlan("glass-2019", "2019-05-23", 4.0, False, False, "Great film, really", "noir", "https://boxd.it/d1"),
        DiaryPlan("heat", "2019-06-01", 4.5, True, True, None, "heist", "https://boxd.it/d2"),
        DiaryPlan("casablanca", "2019-06-03", 5.0, True, False, None, None, None),
        DiaryPlan("dune-2021", "2019-06-05", None, False, False, None, None, None),
    )
    assert len(resolver.calls) == len(set(resolver.calls))
    assert "https://boxd.it/deleted" not in resolver.calls
    assert "https://boxd.it/liked" not in resolver.calls


def test_parse_export_rejects_missing_required_csv() -> None:
    files = {k: v for k, v in FILES.items() if k != "diary.csv"}
    with pytest.raises(ExportFormatError, match="diary.csv"):
        parse_export(make_zip(files), resolver=Resolver())


def test_parse_export_rejects_bad_zip() -> None:
    with pytest.raises(ExportFormatError):
        parse_export(b"not a zip", resolver=Resolver())


def test_parse_export_propagates_resolver_failure() -> None:
    def failing(uri: str) -> str:
        raise ExportNetworkError("Letterboxd unreachable")

    with pytest.raises(ExportNetworkError):
        parse_export(make_zip(), resolver=failing)


def test_resolve_slug_follows_short_link_without_following_redirect(monkeypatch) -> None:
    seen: list[tuple[str, dict]] = []

    def fake_get(url: str, **kwargs):
        seen.append((url, kwargs))
        return httpx.Response(302, headers={"location": "https://letterboxd.com/film/heat/"})

    monkeypatch.setattr(importer.httpx, "get", fake_get)
    assert resolve_slug("https://boxd.it/w1") == "heat"
    assert seen == [("https://boxd.it/w1", {"follow_redirects": False, "timeout": 15.0})]
    assert resolve_slug("https://letterboxd.com/film/glass-2019/") == "glass-2019"


def test_resolve_slug_network_error(monkeypatch) -> None:
    def fake_get(url: str, **kwargs):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(importer.httpx, "get", fake_get)
    with pytest.raises(ExportNetworkError, match="https://boxd.it/w1"):
        resolve_slug("https://boxd.it/w1")


def test_resolve_slug_unexpected_redirect(monkeypatch) -> None:
    monkeypatch.setattr(importer.httpx, "get", lambda url, **kw: httpx.Response(302, headers={"location": "https://letterboxd.com/lists/"}))
    with pytest.raises(ExportFormatError, match="https://boxd.it/w1"):
        resolve_slug("https://boxd.it/w1")
