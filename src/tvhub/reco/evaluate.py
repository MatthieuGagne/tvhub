"""Offline evaluation: rank held-back recent hits against sampled unseen films."""

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from ..library import FilmMeta
from ..taste import DiaryFilm, build_weights, normalized_fits
from .labels import is_hit

DEEP_CUT_VOTES = 2000


@dataclass(frozen=True)
class HistoryFilm:
    meta: FilmMeta
    rating: float | None
    liked: bool
    abandoned: bool
    last_watched: str


@dataclass(frozen=True)
class Metrics:
    hit_rate: float
    ndcg: float
    deep_cut_share: float
    coverage: float
    positives: int


Scorer = Callable[[Sequence[HistoryFilm], Sequence[FilmMeta]], dict[int, float]]


def split_holdout(
    history: Sequence[HistoryFilm], today: date, days: int = 90
) -> tuple[list[HistoryFilm], list[HistoryFilm]]:
    cutoff = (today - timedelta(days=days)).isoformat()
    train = [f for f in history if f.last_watched < cutoff]
    holdout = [f for f in history if f.last_watched >= cutoff]
    return train, holdout


def evaluate(
    history: Sequence[HistoryFilm],
    catalog: Sequence[FilmMeta],
    scorer: Scorer,
    today: date,
    *,
    negatives: int = 100,
    k: int = 10,
    seed: int = 0,
) -> Metrics:
    train, holdout = split_holdout(history, today)
    hits = [f for f in holdout if is_hit(f.rating) and not f.abandoned]
    seen = {f.meta.tmdb_id for f in history}
    pool = [m for m in catalog if m.tmdb_id not in seen]
    rng = random.Random(seed)
    hit_count = 0
    gain = 0.0
    deep = 0
    ranked: set[int] = set()
    top: set[int] = set()
    for f in hits:
        sample = rng.sample(pool, min(negatives, len(pool)))
        candidates = [f.meta, *sample]
        scores = scorer(train, candidates)
        order = sorted(candidates, key=lambda m: (-scores.get(m.tmdb_id, 0.0), m.tmdb_id != f.meta.tmdb_id))
        ranked.update(m.tmdb_id for m in candidates)
        top.update(m.tmdb_id for m in order[:k])
        rank = next(i for i, m in enumerate(order, 1) if m.tmdb_id == f.meta.tmdb_id)
        if rank <= k:
            hit_count += 1
            gain += 1.0 / math.log2(rank + 1)
            deep += f.meta.vote_count < DEEP_CUT_VOTES
    n = len(hits)
    return Metrics(
        hit_rate=hit_count / n if n else 0.0,
        ndcg=gain / n if n else 0.0,
        deep_cut_share=deep / hit_count if hit_count else 0.0,
        coverage=len(top) / len(ranked) if ranked else 0.0,
        positives=n,
    )


def pool_overlap(batches: Sequence[Sequence[int]]) -> float | None:
    pairs = list(zip(batches, batches[1:]))
    if not pairs:
        return None
    return sum(len(set(a) & set(b)) / len(set(a) | set(b)) for a, b in pairs) / len(pairs)


def v2_scorer(train: Sequence[HistoryFilm], candidates: Sequence[FilmMeta]) -> dict[int, float]:
    """The v2 engine's code score: diary taste fit, rescaled 0–100 over the candidates."""
    weights = build_weights(
        [DiaryFilm(f.meta, f.rating, f.liked, abandoned=f.abandoned) for f in train]
    )
    return normalized_fits(list(candidates), weights)

