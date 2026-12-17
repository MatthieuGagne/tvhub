"""Parse a Letterboxd export ZIP into an import plan. No DB writes."""

import csv
import io
import re
import zipfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import httpx

_SLUG_RE = re.compile(r"/film/([a-z0-9-]+)/")
_REQUIRED = ("profile.csv", "watched.csv", "diary.csv", "watchlist.csv")


class ExportFormatError(ValueError):
    """The uploaded file is not a usable Letterboxd export."""


class ExportNetworkError(Exception):
    """Letterboxd could not be reached to resolve a short link."""


@dataclass(frozen=True)
class FilmStub:
    slug: str
    title: str
    year: int | None


@dataclass(frozen=True)
class PlaylistPlan:
    name: str
    description: str | None
    source_url: str | None
    slugs: tuple[str, ...]


@dataclass(frozen=True)
class DiaryPlan:
    slug: str
    watched_date: str
    rating: float | None
    liked: bool
    rewatch: bool
    review_text: str | None
    tags: str | None
    letterboxd_url: str | None


@dataclass(frozen=True)
class ImportPlan:
    films: tuple[FilmStub, ...]
    playlists: tuple[PlaylistPlan, ...]
    diary: tuple[DiaryPlan, ...]


def slug_from_location(location: str) -> str | None:
    m = _SLUG_RE.search(location)
    return m.group(1) if m else None


def resolve_slug(uri: str) -> str:
    """Resolve a Letterboxd film URI (short link or /film/ URL) to its slug."""
    if slug := slug_from_location(uri):
        return slug
    try:
        response = httpx.get(uri, follow_redirects=False, timeout=15.0)
    except httpx.HTTPError as e:
        raise ExportNetworkError(f"could not resolve {uri}: {e}") from e
    slug = slug_from_location(response.headers.get("location", ""))
    if slug is None:
        raise ExportFormatError(f"{uri} did not redirect to a Letterboxd film page")
    return slug


def _rows(zf: zipfile.ZipFile, name: str) -> list[dict[str, str]]:
    try:
        text = zf.read(name).decode("utf-8-sig")
    except KeyError as e:
        if name in _REQUIRED:
            raise ExportFormatError(f"missing {name} in export ZIP") from e
        return []
    return [
        {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        for row in csv.DictReader(io.StringIO(text))
        if any((v or "").strip() for v in row.values())
    ]


def _year(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def _rating(value: str | None) -> float | None:
    return float(value) if value else None


def _parse_list(text: str, filename: str) -> tuple[dict[str, str], list[dict[str, str]]]:
    rows = list(csv.reader(io.StringIO(text)))
    if rows and rows[0] and rows[0][0].strip().lower().startswith("letterboxd list export"):
        rows = rows[1:]
    sections: list[list[list[str]]] = [[]]
    for row in rows:
        if any(cell.strip() for cell in row):
            sections[-1].append(row)
        elif sections[-1]:
            sections.append([])

    def section(header: str) -> list[dict[str, str]]:
        found = next((s for s in sections if s and s[0] and s[0][0].strip() == header), None)
        if found is None:
            raise ExportFormatError(f"{filename}: missing {header} section")
        keys = [c.strip() for c in found[0]]
        return [
            {k: (row[i].strip() if i < len(row) else "") for i, k in enumerate(keys)}
            for row in found[1:]
        ]

    meta = section("Date")
    if not meta:
        raise ExportFormatError(f"{filename}: missing list metadata row")
    return meta[0], section("Position")


def parse_export(data: bytes, resolver: Callable[[str], str] = resolve_slug) -> ImportPlan:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ExportFormatError("not a valid ZIP file") from e

    with zf:
        profile = _rows(zf, "profile.csv")
        watchlist = _rows(zf, "watchlist.csv")
        diary_rows = _rows(zf, "diary.csv")
        reviews_rows = _rows(zf, "reviews.csv")
        ratings_rows = _rows(zf, "ratings.csv")
        watched_rows = _rows(zf, "watched.csv")
        liked_rows = _rows(zf, "likes/films.csv")
        list_names = sorted(
            n for n in zf.namelist()
            if n.startswith("lists/") and n.endswith(".csv") and "/" not in n[len("lists/"):]
        )
        lists = []
        for name in list_names:
            try:
                text = zf.read(name).decode("utf-8-sig")
            except UnicodeDecodeError as e:
                raise ExportFormatError(f"{name}: not valid UTF-8") from e
            meta, film_rows = _parse_list(text, name)
            lists.append((meta, film_rows))

    # Every film reference: uri -> (title, year). First occurrence wins.
    film_refs: dict[str, tuple[str, int | None]] = {}

    def add_ref(uri: str, title: str, year: str | None) -> None:
        if uri and uri not in film_refs:
            film_refs[uri] = (title, _year(year))

    for meta, film_rows in lists:
        for row in film_rows:
            add_ref(row.get("URL", ""), row.get("Name", ""), row.get("Year"))
    for row in watchlist:
        add_ref(row.get("Letterboxd URI", ""), row.get("Name", ""), row.get("Year"))
    for row in diary_rows:
        add_ref(row.get("Letterboxd URI", ""), row.get("Name", ""), row.get("Year"))
    for row in watched_rows:
        add_ref(row.get("Letterboxd URI", ""), row.get("Name", ""), row.get("Year"))

    uris = list(film_refs)
    if not uris:
        return ImportPlan(films=(), playlists=(), diary=())
    with ThreadPoolExecutor(max_workers=8) as pool:
        slugs = list(pool.map(resolver, uris))
    uri_slug = dict(zip(uris, slugs))

    films: dict[str, FilmStub] = {}
    for uri, (title, year) in film_refs.items():
        slug = uri_slug[uri]
        films.setdefault(slug, FilmStub(slug, title, year))

    def dedupe(uris_in_order: list[str]) -> tuple[str, ...]:
        seen: list[str] = []
        for uri in uris_in_order:
            slug = uri_slug.get(uri)
            if slug and slug not in seen:
                seen.append(slug)
        return tuple(seen)

    playlists: list[PlaylistPlan] = []
    username = profile[0].get("Username", "") if profile else ""
    if not username:
        raise ExportFormatError("profile.csv: missing Username")
    playlists.append(
        PlaylistPlan(
            "Watchlist",
            None,
            f"https://letterboxd.com/{username}/watchlist/",
            dedupe([row.get("Letterboxd URI", "") for row in watchlist]),
        )
    )
    for meta, film_rows in lists:
        playlists.append(
            PlaylistPlan(
                meta.get("Name", ""),
                meta.get("Description") or "",
                meta.get("URL") or None,
                dedupe([row.get("URL", "") for row in film_rows]),
            )
        )

    reviews = {row["Letterboxd URI"]: row for row in reviews_rows if row.get("Letterboxd URI")}
    ratings = {
        row["Letterboxd URI"]: _rating(row.get("Rating"))
        for row in ratings_rows
        if row.get("Letterboxd URI") and row.get("Rating")
    }

    # A like is per film. Liking marks a film watched, so liked URIs are already resolved via watched.csv.
    liked_slugs = {
        slug for row in liked_rows if (slug := uri_slug.get(row.get("Letterboxd URI", "")))
    }

    diary: list[DiaryPlan] = []
    logged_slugs: set[str] = set()
    for row in diary_rows:
        uri = row.get("Letterboxd URI", "")
        if not uri:
            continue
        slug = uri_slug[uri]
        review = reviews.get(uri, {})
        rewatch = row.get("Rewatch", "").lower() == "yes" or review.get("Rewatch", "").lower() == "yes"
        rating = _rating(row.get("Rating")) if row.get("Rating") else _rating(review.get("Rating"))
        tags = row.get("Tags") or review.get("Tags") or None
        diary.append(
            DiaryPlan(
                slug,
                row.get("Watched Date") or row.get("Date", ""),
                rating,
                liked=slug in liked_slugs,
                rewatch=rewatch,
                review_text=review.get("Review") or None,
                tags=tags,
                letterboxd_url=uri,
            )
        )
        logged_slugs.add(slug)

    for row in watched_rows:
        uri = row.get("Letterboxd URI", "")
        if not uri:
            continue
        slug = uri_slug[uri]
        if slug in logged_slugs:
            continue
        logged_slugs.add(slug)
        diary.append(
            DiaryPlan(slug, row.get("Date", ""), ratings.get(uri), slug in liked_slugs, False, None, None, None)
        )

    return ImportPlan(
        films=tuple(films.values()),
        playlists=tuple(playlists),
        diary=tuple(diary),
    )
