"""Learner features and leave-one-out taste profiles."""

import math
import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime

from ..library import FilmMeta
from ..taste import DiaryFilm, Weights, _avg, _decade, _mean_by_key, _w, build_weights
from . import labels

FEATURE_NAMES: tuple[str, ...] = (
    "crowd_pos_max",
    "crowd_pos_mean",
    "crowd_neg_max",
    "crowd_neg_mean",
    "content_pos_max",
    "content_pos_mean",
    "content_neg_max",
    "content_neg_mean",
    "director_fit",
    "cast_fit",
    "keyword_fit",
    "genre_mean",
    "decade_fit",
    "age_years",
    "log_votes",
    "vote_average",
)

NAN = float("nan")


def year_from_timestamp(now: str) -> int:
    try:
        return datetime.fromisoformat(now).year
    except ValueError:
        return date.today().year
# Distinct from evaluate.SEED so sampled training negatives never replay the eval's negative draws.
SAMPLE_SEED = 7


@dataclass(frozen=True)
class Profile:
    positive: frozenset[int]
    negative: frozenset[int]
    weights: Weights
    genres: dict[str, float]

    @classmethod
    def from_films(cls, films: Sequence[DiaryFilm]) -> "Profile":
        positive: set[int] = set()
        negative: set[int] = set()
        genre_acc: dict[str, list[float]] = defaultdict(list)
        for f in films:
            label = labels.diary_label(f)
            if label is None:
                continue
            target = label[0]
            if target == 1:
                positive.add(f.meta.tmdb_id)
            elif target == 0:
                negative.add(f.meta.tmdb_id)
            score = _w(f)
            if score is None:
                continue
            for genre in f.meta.genres:
                genre_acc[genre].append(score)
        genres = _mean_by_key(genre_acc)
        return cls(
            positive=frozenset(positive),
            negative=frozenset(negative),
            weights=build_weights(films),
            genres=genres,
        )


def _affinity(
    neighbors: Sequence[tuple[int, float]] | None, ids: frozenset[int]
) -> tuple[float, float]:
    if neighbors is None:
        return NAN, NAN
    hits = [(i, s) for i, s in neighbors if i in ids]
    if not hits:
        return NAN, NAN
    scores = [s for _, s in hits]
    return max(scores), _avg(scores)


def film_features(
    meta: FilmMeta,
    profile: Profile,
    neighbors: tuple[list[tuple[int, float]], list[tuple[int, float]]] | None,
    *,
    this_year: int,
) -> list[float]:
    crowd, content = neighbors if neighbors is not None else (None, None)
    w = profile.weights

    directors = [w.directors[p] for p, _ in meta.directors if p in w.directors]
    cast = sorted((w.cast[p] for p, _ in meta.cast if p in w.cast), reverse=True)[:3]
    keywords = sorted((w.keywords[k] for k, _ in meta.keywords if k in w.keywords), reverse=True)[:5]
    genres = [profile.genres[g] for g in meta.genres if g in profile.genres]
    decade = _decade(meta)
    decade_fit = w.decades.get(decade, 0.0) if decade is not None else 0.0
    if meta.release_date and meta.release_date[:4].isdigit():
        age_years = float(this_year - int(meta.release_date[:4]))
    else:
        age_years = NAN

    return [
        *_affinity(crowd, profile.positive),
        *_affinity(crowd, profile.negative),
        *_affinity(content, profile.positive),
        *_affinity(content, profile.negative),
        max(directors, default=0.0),
        _avg(cast),
        _avg(keywords),
        _avg(genres),
        decade_fit,
        age_years,
        math.log1p(meta.vote_count),
        meta.vote_average,
    ]


def training_rows(
    films: Sequence[DiaryFilm],
    neighbors_of: Callable[[int], tuple | None],
    *,
    this_year: int,
) -> list[tuple[list[float], int, float]]:
    rows: list[tuple[list[float], int, float]] = []
    for film in films:
        label = labels.diary_label(film)
        if label is None:
            continue
        profile = Profile.from_films([f for f in films if f is not film])
        features = film_features(
            film.meta, profile, neighbors_of(film.meta.tmdb_id), this_year=this_year
        )
        rows.append((features, label[0], label[1]))
    return rows


def training_rows_from_labelled(
    labelled: Sequence[tuple[FilmMeta, tuple[int, float]]],
    profile_films: Sequence[DiaryFilm],
    neighbors_of: Callable[[int], tuple | None],
    *,
    this_year: int,
    profile: Profile | None = None,
) -> list[tuple[list[float], int, float]]:
    """Training rows for diary and feedback-only labels: diary films stay leave-one-out."""
    rows = training_rows(profile_films, neighbors_of, this_year=this_year)
    covered = {f.meta.tmdb_id for f in profile_films if labels.diary_label(f) is not None}
    profile = profile or Profile.from_films(profile_films)
    for meta, (target, weight) in labelled:
        if meta.tmdb_id in covered:
            continue
        features = film_features(meta, profile, neighbors_of(meta.tmdb_id), this_year=this_year)
        rows.append((features, target, weight))
    return rows


def sampled_training_rows(
    labelled: Sequence[tuple[FilmMeta, tuple[int, float]]],
    profile_films: Sequence[DiaryFilm],
    catalog: Sequence[FilmMeta],
    neighbors_of: Callable[[int], tuple | None],
    *,
    this_year: int,
    per_film: int = 3,
    seed: int = SAMPLE_SEED,
) -> list[tuple[list[float], int, float]]:
    """Labelled rows plus sampled unseen catalog negatives (target 0, weight 1.0)."""
    profile = Profile.from_films(profile_films)
    rows = training_rows_from_labelled(
        labelled, profile_films, neighbors_of, this_year=this_year, profile=profile
    )
    seen = {f.meta.tmdb_id for f in profile_films} | {meta.tmdb_id for meta, _ in labelled}
    pool = sorted((m for m in catalog if m.tmdb_id not in seen), key=lambda m: m.tmdb_id)
    n = min(len(labelled) * per_film, len(pool))
    if n == 0:
        return rows
    sampled = random.Random(seed).sample(pool, n)
    for meta in sampled:
        features = film_features(meta, profile, neighbors_of(meta.tmdb_id), this_year=this_year)
        rows.append((features, 0, 1.0))
    return rows
