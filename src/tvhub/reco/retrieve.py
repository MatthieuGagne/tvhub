"""Refill retrieval: which positives seed this refill, and the candidates their neighbours give."""

import random
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from typing import Any, TypeVar

from .neighbors import NeighborSet

T = TypeVar("T")

NEIGHBOUR_SEEDS = 12
PER_SEED = 25


def rotate(
    items: Sequence[T], index: int, n: int, *, salt: int = 0, key: Callable[[T], Any] | None = None
) -> list[T]:
    """Window `index` of size `n` over a fixed shuffle of `items`: successive refills walk the whole set.

    The shuffle is seeded and taken over the items sorted by `key` (the item itself when omitted), so it
    does not depend on input order and survives restarts; a new positive changes the shuffle, which is fine.
    """
    if not items:
        return []
    order = sorted(items, key=key)
    random.Random(salt).shuffle(order)
    if len(order) <= n:
        return order
    start = (index * n) % len(order)
    return [order[(start + i) % len(order)] for i in range(n)]


def neighbour_candidates(sets: Iterable[NeighborSet], per_seed: int) -> dict[int, float]:
    """Candidate id -> summed similarity over the top `per_seed` crowd and content neighbours of each seed."""
    scores: defaultdict[int, float] = defaultdict(float)
    for s in sets:
        for column in (s.crowd, s.content):
            for tmdb_id, score in column[:per_seed]:
                scores[tmdb_id] += score
    return dict(scores)
