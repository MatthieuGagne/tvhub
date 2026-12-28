"""LightGBM ranker trained on learner features, plus the promotion gate."""

from collections.abc import Callable, Sequence

import lightgbm as lgb
import numpy as np

from ..library import FilmMeta
from ..taste import DiaryFilm
from . import labels
from .evaluate import Metrics
from .features import Profile, film_features, sampled_training_rows

PARAMS = {
    "objective": "binary",
    "max_depth": 4,
    "num_leaves": 15,
    "min_child_samples": 5,
    "seed": 0,
    "verbose": -1,
}
NUM_BOOST_ROUND = 50


def train(rows: Sequence[tuple[list[float], int, float]]) -> lgb.Booster:
    X = np.asarray([r[0] for r in rows], dtype=np.float64)
    y = np.asarray([r[1] for r in rows], dtype=np.float64)
    w = np.asarray([r[2] for r in rows], dtype=np.float64)
    return lgb.train(PARAMS, lgb.Dataset(X, label=y, weight=w), num_boost_round=NUM_BOOST_ROUND)


def predict(booster: lgb.Booster, rows: Sequence[Sequence[float]]) -> list[float]:
    return [float(p) for p in booster.predict(np.asarray(rows, dtype=np.float64))]


def ranker_scorer(
    films: Sequence[DiaryFilm],
    neighbors_of: Callable[[int], tuple | None],
    *,
    this_year: int,
    catalog: Sequence[FilmMeta],
) -> Callable[[Sequence[FilmMeta]], dict[int, float]]:
    labelled = [(f.meta, label) for f in films if (label := labels.diary_label(f)) is not None]
    rows = sampled_training_rows(labelled, films, catalog, neighbors_of, this_year=this_year)
    booster = train(rows)
    profile = Profile.from_films(films)

    def score(candidates: Sequence[FilmMeta]) -> dict[int, float]:
        feats = [
            film_features(m, profile, neighbors_of(m.tmdb_id), this_year=this_year)
            for m in candidates
        ]
        probs = predict(booster, feats)
        return {m.tmdb_id: p for m, p in zip(candidates, probs)}

    return score


def gate(new: Metrics, v2: Metrics, active: Metrics | None) -> tuple[bool, str]:
    if new.ndcg <= v2.ndcg:
        return False, f"NDCG {new.ndcg:.3f} <= v2 {v2.ndcg:.3f}"
    if new.hit_rate < v2.hit_rate:
        return False, f"hit rate {new.hit_rate:.3f} < v2 {v2.hit_rate:.3f}"
    if active is not None and new.hit_rate < active.hit_rate:
        return False, f"hit rate {new.hit_rate:.3f} < active {active.hit_rate:.3f}"
    return True, "pass"
