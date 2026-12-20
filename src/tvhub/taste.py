"""Diary taste weights and fit scoring."""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from .library import FilmMeta
from .text import plain


@dataclass(frozen=True)
class DiaryFilm:
    meta: FilmMeta
    rating: float | None
    liked: bool
    title: str = ""
    abandoned: bool = False
    want: bool = False


@dataclass(frozen=True)
class Weights:
    directors: dict[int, float] = field(default_factory=dict)
    cast: dict[int, float] = field(default_factory=dict)
    keywords: dict[int, float] = field(default_factory=dict)
    decades: dict[int, float] = field(default_factory=dict)


ABANDONED_WEIGHT = -3.0


def _w(f: DiaryFilm) -> float | None:
    if f.abandoned:
        return ABANDONED_WEIGHT
    if f.rating is None:
        return 1.0 if f.liked else None
    return (f.rating - 3.0) + (0.5 if f.liked else 0.0)


def _decade(meta: FilmMeta) -> int | None:
    if not meta.release_date or not meta.release_date[:4].isdigit():
        return None
    return int(meta.release_date[:3]) * 10


def _avg(xs: Sequence[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _mean_by_key(scores: dict[int, list[float]]) -> dict[int, float]:
    return {k: sum(v) / len(v) for k, v in scores.items()}


def build_weights(films: Sequence[DiaryFilm]) -> Weights:
    acc: dict[str, dict[int, list[float]]] = {
        k: defaultdict(list) for k in ("directors", "cast", "keywords", "decades")
    }
    for f in films:
        w = _w(f)
        if w is None:
            continue
        for pid, _ in f.meta.directors:
            acc["directors"][pid].append(w)
        for pid, _ in f.meta.cast[:5]:
            acc["cast"][pid].append(w)
        for kid, _ in f.meta.keywords:
            acc["keywords"][kid].append(w)
        if (d := _decade(f.meta)) is not None:
            acc["decades"][d].append(w)
    return Weights(**{k: _mean_by_key(v) for k, v in acc.items()})


def raw_fit(meta: FilmMeta, w: Weights) -> float:
    directors = [w.directors[p] for p, _ in meta.directors if p in w.directors]
    cast = sorted((w.cast[p] for p, _ in meta.cast if p in w.cast), reverse=True)[:3]
    kws = sorted((w.keywords[k] for k, _ in meta.keywords if k in w.keywords), reverse=True)[:5]
    dec = w.decades.get(d, 0.0) if (d := _decade(meta)) is not None else 0.0
    return (
        0.2 * (max(directors) if directors else 0.0)
        + 0.2 * _avg(cast)
        + 0.5 * _avg(kws)
        + 0.1 * dec
    )


def normalized_fits(metas: Sequence[FilmMeta], w: Weights) -> dict[int, float]:
    if not metas:
        return {}
    raw = {m.tmdb_id: raw_fit(m, w) for m in metas}
    lo, hi = min(raw.values()), max(raw.values())
    if hi == lo:
        return {tmdb_id: 50.0 for tmdb_id in raw}
    span = hi - lo
    return {tmdb_id: (score - lo) / span * 100.0 for tmdb_id, score in raw.items()}


LOVE_MIN_RATING = 4.0
LOVE_SEEDS_PER_DIRECTOR = 3


def love_seeds(films: Sequence[DiaryFilm], favourites: Sequence[str]) -> dict[int, str]:
    """Top-rated diary films by each favourite director: TMDB id -> film title.

    Their TMDB recommendations become "Because you loved X" candidates.
    """
    favs = {plain(name) for name in favourites}
    by_director: dict[str, list[DiaryFilm]] = defaultdict(list)
    for f in films:
        if f.rating is None or f.rating < LOVE_MIN_RATING:
            continue
        for _, name in f.meta.directors:
            if plain(name) in favs:
                by_director[name].append(f)
                break
    out: dict[int, str] = {}
    for name, loved in by_director.items():
        loved.sort(key=lambda f: (-(f.rating or 0.0), -f.liked, f.meta.tmdb_id))
        for f in loved[:LOVE_SEEDS_PER_DIRECTOR]:
            out.setdefault(f.meta.tmdb_id, f.title)
    return out


GENRE_FADE_DAYS = 60
GENRE_POINTS = 20.0
GENRE_PENALTY_CAP = 40.0


def genre_penalties(answers: Iterable[tuple[Sequence[str], float]]) -> dict[str, float]:
    """Current "Not my genre" weight per genre from (genres, age in days) answers.

    Each answer spreads one point over its genres; the point fades linearly to 0 at GENRE_FADE_DAYS.
    """
    out: dict[str, float] = defaultdict(float)
    for genres, age_days in answers:
        if not genres or age_days >= GENRE_FADE_DAYS:
            continue
        share = (1.0 - max(0.0, age_days) / GENRE_FADE_DAYS) / len(genres)
        for genre in genres:
            out[genre] += share
    return dict(out)


def genre_penalty(genres: Sequence[str], penalties: dict[str, float]) -> float:
    """Points a candidate loses for its genres."""
    raw = GENRE_POINTS * sum(penalties.get(g, 0.0) for g in genres)
    return round(min(GENRE_PENALTY_CAP, raw), 1)
