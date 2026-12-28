"""Offline evaluation: k-fold, each held-out hit ranked against sampled unseen films.

Diary dates are not viewing dates (Letterboxd imports and seen sessions log dozens of films on one
day), so the split is a seeded random k-fold over rated films rather than a recent-days holdout.
"""

import math
import random
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

from .. import library
from ..config import DEEP_CUT_VOTES
from ..library import FilmMeta
from ..taste import DiaryFilm, build_weights, normalized_fits
from .labels import is_hit

N_FOLDS = 5
NEGATIVES = 100
K = 10
SEED = 0


@dataclass(frozen=True)
class Metrics:
    hit_rate: float
    ndcg: float
    deep_cut_share: float
    coverage: float
    positives: int


Scorer = Callable[[Sequence[DiaryFilm]], Callable[[Sequence[FilmMeta]], dict[int, float]]]


def diary_films(rows: Sequence[sqlite3.Row], metas: Mapping[int, FilmMeta]) -> list[DiaryFilm]:
    return [
        DiaryFilm(metas[row["tmdb_id"]], row["rating"], bool(row["liked"]), abandoned=bool(row["abandoned"]))
        for row in rows
        if row["tmdb_id"] in metas
    ]


def load_history(conn: sqlite3.Connection) -> list[DiaryFilm]:
    rows = library.rated_history(conn)
    metas = library.get_tmdb_meta(conn, [r["tmdb_id"] for r in rows])
    return diary_films(rows, metas)


def evaluation_catalog(
    conn: sqlite3.Connection, history: Sequence[DiaryFilm], labelled: Sequence[tuple[FilmMeta, tuple[int, float]]], *, require_version: bool = True
) -> list[FilmMeta]:
    """MovieLens-catalog films not in the labelled history: the eval/negative-sampling pool."""
    from . import artifacts

    ids = artifacts.crowd_catalog(conn)
    if not ids and require_version:
        raise SystemExit("error: no active reco version; run `tvhub reco build` first")
    metas = library.get_tmdb_meta(conn, ids)
    seen = {f.meta.tmdb_id for f in history} | {meta.tmdb_id for meta, _ in labelled}
    return [metas[i] for i in ids if i in metas and i not in seen]


def evaluate_ranker(
    conn: sqlite3.Connection, history: Sequence[DiaryFilm], catalog: Sequence[FilmMeta], *, this_year: int
) -> Metrics:
    """Ranker metrics on the same folds and catalog as the v2 baseline."""
    from . import artifacts, ranker

    return evaluate(
        history,
        catalog,
        lambda train: ranker.ranker_scorer(
            train, lambda i: artifacts.neighbors(conn, i), this_year=this_year, catalog=catalog
        ),
    )


def folds(
    history: Sequence[DiaryFilm], k: int = N_FOLDS, seed: int = SEED
) -> list[tuple[list[DiaryFilm], list[DiaryFilm]]]:
    """Seeded k-fold split: every film is held out exactly once, trained on the other folds."""
    order = sorted(history, key=lambda f: f.meta.tmdb_id)
    random.Random(seed).shuffle(order)
    parts = [order[i::k] for i in range(k)]
    return [([f for j, p in enumerate(parts) if j != i for f in p], parts[i]) for i in range(k)]


def evaluate(
    history: Sequence[DiaryFilm],
    catalog: Sequence[FilmMeta],
    scorer: Scorer,
    *,
    n_folds: int = N_FOLDS,
    negatives: int = NEGATIVES,
    k: int = K,
    seed: int = SEED,
) -> Metrics:
    seen = {f.meta.tmdb_id for f in history}
    pool = [m for m in catalog if m.tmdb_id not in seen]
    rng = random.Random(seed)
    n = hit_count = deep = 0
    gain = 0.0
    ranked: set[int] = set()
    top: set[int] = set()
    for train, holdout in folds(history, n_folds, seed):
        score = scorer(train)
        for f in holdout:
            if not is_hit(f.rating) or f.abandoned:
                continue
            n += 1
            sample = rng.sample(pool, min(negatives, len(pool)))
            candidates = [f.meta, *sample]
            scores = score(candidates)
            # Ties rank the held-out film last, so a flat scorer cannot score hits by accident.
            order = sorted(candidates, key=lambda m: (-scores.get(m.tmdb_id, 0.0), m.tmdb_id == f.meta.tmdb_id))
            ranked.update(m.tmdb_id for m in candidates)
            top.update(m.tmdb_id for m in order[:k])
            rank = next(i for i, m in enumerate(order, 1) if m.tmdb_id == f.meta.tmdb_id)
            if rank <= k:
                hit_count += 1
                gain += 1.0 / math.log2(rank + 1)
                deep += f.meta.vote_count < DEEP_CUT_VOTES
    return Metrics(
        hit_rate=hit_count / n if n else 0.0,
        ndcg=gain / n if n else 0.0,
        deep_cut_share=deep / hit_count if hit_count else 0.0,
        coverage=len(top) / len(ranked) if ranked else 0.0,
        positives=n,
    )


def pool_overlap(batches: Sequence[Sequence[int]]) -> float | None:
    """Mean Jaccard similarity of consecutive candidate sets; None with fewer than two."""
    pairs = list(zip(batches, batches[1:]))
    if not pairs:
        return None
    return sum(len(set(a) & set(b)) / len(set(a) | set(b)) for a, b in pairs) / len(pairs)


def v2_scorer(train: Sequence[DiaryFilm]) -> Callable[[Sequence[FilmMeta]], dict[int, float]]:
    """The v2 engine's code score: diary taste fit, rescaled 0–100 over the candidates."""
    weights = build_weights(train)

    def score(candidates: Sequence[FilmMeta]) -> dict[int, float]:
        return normalized_fits(list(candidates), weights)

    return score
