"""Recommendation candidate pools from TMDB: 'For you' (similar to the user's 5-star films)
and 'Acclaimed' (top rated, boosted when they share directors or cast with those films)."""

import logging
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal

from .text import plain
from .tmdb import Tmdb, TmdbError, TmdbMovie

log = logging.getLogger(__name__)

SEED_LIMIT = 30
FOR_YOU_MIN_VOTES = 300
ACCLAIMED_MIN_VOTES = 1500
TOP_RATED_PAGES = 5
TOP_PEOPLE = 20
POOL_LIMIT = 300
PERSON_BOOST = 0.2
BOTH_BONUS = 0.15

Origin = Literal["for_you", "acclaimed", "both"]


@dataclass(frozen=True)
class PoolCandidate:
    tmdb_id: int
    title: str
    year: int | None
    rank: int
    score: float
    origin: Origin


def _normalize(scores: dict[int, float]) -> dict[int, float]:
    if not scores:
        return {}
    lo, hi = min(scores.values()), max(scores.values())
    if hi == lo:
        return {k: 1.0 for k in scores}
    return {k: (v - lo) / (hi - lo) for k, v in scores.items()}


def build_pool(
    tmdb: Tmdb, seeds: Sequence[Any], excluded_tmdb: set[int], excluded_titles: set[str]
) -> list[PoolCandidate] | None:
    """None when TMDB failed; an empty list means a healthy TMDB returned no candidates."""
    try:
        return _build(tmdb, seeds, excluded_tmdb, excluded_titles)
    except TmdbError as e:
        log.warning("TMDB pools unavailable: %s", e)
        return None


def _build(tmdb: Tmdb, seeds: Sequence[Any], excluded_tmdb: set[int], excluded_titles: set[str]) -> list[PoolCandidate]:
    meta: dict[int, TmdbMovie] = {}

    def keep(m: TmdbMovie) -> bool:
        return m.tmdb_id not in excluded_tmdb and plain(m.title) not in excluded_titles

    hits: Counter[int] = Counter()
    people: Counter[int] = Counter()
    ok_seeds = 0
    for s in seeds:
        try:
            details = tmdb.details(s["tmdb_id"])
            recommendations = tmdb.recommendations(s["tmdb_id"])
        except TmdbError as e:
            log.warning("TMDB seed %s skipped: %s", s["tmdb_id"], e)
            continue
        ok_seeds += 1
        for pid, _ in details.directors:
            people[pid] += 2
        for pid, _ in details.cast:
            people[pid] += 1
        for m in recommendations:
            if keep(m) and m.vote_count >= FOR_YOU_MIN_VOTES:
                meta[m.tmdb_id] = m
                hits[m.tmdb_id] += 1
    if seeds and not ok_seeds:
        raise TmdbError("all seed lookups failed")
    for_you = {i: n + (meta[i].vote_average - 6.5) for i, n in hits.items()}

    acclaimed_people: defaultdict[int, int] = defaultdict(int)
    for page in range(1, TOP_RATED_PAGES + 1):
        for m in tmdb.top_rated(page):
            if keep(m) and m.vote_count >= ACCLAIMED_MIN_VOTES:
                meta[m.tmdb_id] = m
                acclaimed_people[m.tmdb_id] += 0
    for pid, weight in people.most_common(TOP_PEOPLE):
        if weight < 2:
            break
        for m in tmdb.discover_with_person(pid, ACCLAIMED_MIN_VOTES):
            if keep(m):
                meta[m.tmdb_id] = m
                acclaimed_people[m.tmdb_id] += 1
    acclaimed = {i: (meta[i].vote_average - 7) / 2 + PERSON_BOOST * n for i, n in acclaimed_people.items()}

    fy, ac = _normalize(for_you), _normalize(acclaimed)
    blended = {
        i: 0.5 * fy.get(i, 0.0) + 0.5 * ac.get(i, 0.0) + (BOTH_BONUS if i in fy and i in ac else 0.0)
        for i in set(fy) | set(ac)
    }
    ordered = sorted(blended, key=lambda i: (-blended[i], i))[:POOL_LIMIT]
    return [
        PoolCandidate(
            tmdb_id=i, title=meta[i].title, year=meta[i].year, rank=rank, score=round(blended[i] * 100, 1),
            origin="both" if i in fy and i in ac else ("for_you" if i in fy else "acclaimed"),
        )
        for rank, i in enumerate(ordered, 1)
    ]
