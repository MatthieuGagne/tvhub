"""Pick one set of films: relevance-ordered MMR with deep-cut and recent-release quotas."""

from collections.abc import Callable, Sequence
from datetime import date
from typing import TypeVar

from .library import FilmMeta
from .slots import _release_date, _years_before

T = TypeVar("T")


def is_deep_cut(meta: FilmMeta | None, max_votes: int) -> bool:
    return meta is not None and meta.vote_count < max_votes


def is_recent(meta: FilmMeta | None, today: date, years: int) -> bool:
    if meta is None:
        return False
    released = _release_date(meta)
    return released is not None and released > _years_before(today, years)


def _features(meta: FilmMeta | None) -> frozenset[str]:
    if meta is None:
        return frozenset()
    return frozenset(
        [f"g:{g}" for g in meta.genres]
        + [f"k:{kid}" for kid, _ in meta.keywords]
        + [f"d:{pid}" for pid, _ in meta.directors]
    )


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard overlap of genres, keywords and directors."""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def select(
    cands: Sequence[T],
    k: int,
    relevance: Callable[[T], float],
    meta: Callable[[T], FilmMeta | None],
    *,
    today: date,
    deep_cut_votes: int,
    min_deep_cuts: int,
    recent_years: int,
    min_recent: int,
    mmr_lambda: float,
) -> list[T]:
    """Greedy MMR pick of up to k candidates.

    Relevance is scaled to 0..1 across the candidates so it is comparable to similarity. Once the open
    slots of the quotas require the remaining picks, only candidates that advance a still-open quota
    (or satisfy both, when the deficits exceed the picks left) are eligible; a quota the candidates
    cannot meet is skipped so the set still fills.
    """
    if not cands:
        return []
    rel = [relevance(c) for c in cands]
    lo, hi = min(rel), max(rel)
    span = (hi - lo) or 1.0
    norm = [(r - lo) / span for r in rel]
    metas = [meta(c) for c in cands]
    feats = [_features(m) for m in metas]
    deep = [is_deep_cut(m, deep_cut_votes) for m in metas]
    recent = [is_recent(m, today, recent_years) for m in metas]

    picked: list[int] = []
    penalty = [0.0] * len(cands)
    remaining = list(range(len(cands)))
    need_deep, need_recent = min_deep_cuts, min_recent
    weight = 1 - mmr_lambda

    def mmr(i: int) -> tuple[float, int]:
        return (mmr_lambda * norm[i] - weight * penalty[i], -i)

    while remaining and len(picked) < k:
        left = k - len(picked)
        pool = remaining
        total_need = need_deep + need_recent
        if total_need >= left:
            both = [i for i in pool if deep[i] and recent[i]]
            if total_need > left and both:
                pool = both
            else:
                advancing = [
                    i
                    for i in pool
                    if (need_deep > 0 and deep[i]) or (need_recent > 0 and recent[i])
                ]
                if advancing:
                    pool = advancing

        best = max(pool, key=mmr)
        picked.append(best)
        remaining.remove(best)
        picked_feats = feats[best]
        for i in remaining:
            s = similarity(picked_feats, feats[i])
            if s > penalty[i]:
                penalty[i] = s
        need_deep = max(0, need_deep - deep[best])
        need_recent = max(0, need_recent - recent[best])
    return [cands[i] for i in picked]
