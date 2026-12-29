"""TMDB candidate pools: seen sessions use the acclaimed/seed pool (build_pool); recommendations
gather candidates from seeds, people and keywords (gather)."""

import logging
from collections import Counter, defaultdict
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from .config import RecommendConfig
from .reco.mood import MoodQuery
from .slots import _years_before
from .taste import Weights
from .text import plain
from .tmdb import GENRES, META_WORKERS, Tmdb, TmdbError, TmdbMovie

log = logging.getLogger(__name__)

SEED_LIMIT = 30
DISCOVER_PAGES = 3
FOR_YOU_MIN_VOTES = 300
ACCLAIMED_MIN_VOTES = 1500
# TMDB discover thresholds for the person/keyword gathers; serving no longer drops films by votes.
NEW_MIN_VOTES = 50
GEM_MIN_VOTES = 150
TOP_RATED_PAGES = 5
RECOMMENDATION_PAGES = 2
TOP_PEOPLE = 20
POOL_LIMIT = 300
PERSON_BOOST = 0.2
BOTH_BONUS = 0.15
TOP_KEYWORDS = 15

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


def _recommendations(tmdb: Tmdb, tmdb_id: int) -> tuple[list[TmdbMovie], bool]:
    """Recommendation pages for a film, and whether any page succeeded."""
    movies: list[TmdbMovie] = []
    ok = False
    for page in range(1, RECOMMENDATION_PAGES + 1):
        try:
            found = tmdb.recommendations(tmdb_id, page)
        except TmdbError as e:
            log.warning("TMDB film %s recommendations page %d skipped: %s", tmdb_id, page, e)
            break
        ok = True
        movies.extend(found)
    return movies, ok


def gather(
    tmdb: Tmdb,
    seeds: Sequence[Any],
    weights: Weights,
    cfg: RecommendConfig,
    today: date,
    excluded_tmdb: set[int],
    love_seeds: Sequence[int],
    page: int = 1,
) -> tuple[dict[int, TmdbMovie], set[int], dict[int, int]] | None:
    """Gather candidates from seed recommendations, people, loved films and keywords.

    Returns None when no TMDB call succeeded. Candidates in ``excluded_tmdb`` are
    filtered out and returned as the second value. The third value maps candidates
    TMDB recommended from a ``love_seeds`` film to that film's TMDB id.
    """
    meta: dict[int, TmdbMovie] = {}
    excluded: set[int] = set()

    def keep(m: TmdbMovie) -> None:
        if m.tmdb_id in excluded_tmdb:
            excluded.add(m.tmdb_id)
        else:
            meta[m.tmdb_id] = m

    any_ok = False
    people: Counter[int] = Counter()
    for s in seeds:
        sid = s["tmdb_id"]
        try:
            details = tmdb.details(sid)
        except TmdbError as e:
            log.warning("TMDB seed %s skipped: %s", sid, e)
            continue
        any_ok = True
        for pid, _ in details.directors:
            people[pid] += 2
        for pid, _ in details.cast:
            people[pid] += 1
        recommendations, ok = _recommendations(tmdb, sid)
        if ok:
            any_ok = True
        for m in recommendations:
            keep(m)

    queried: set[int] = set()
    for pid, weight in people.most_common(TOP_PEOPLE):
        if weight < 2:
            break
        queried.add(pid)
        try:
            found = tmdb.discover_with_person(pid, NEW_MIN_VOTES, page=page)
        except TmdbError as e:
            log.warning("TMDB person %s skipped: %s", pid, e)
            continue
        any_ok = True
        for m in found:
            keep(m)

    love_origin: dict[int, int] = {}
    for sid in love_seeds:
        recommendations, ok = _recommendations(tmdb, sid)
        if not ok:
            continue
        any_ok = True
        for m in recommendations:
            keep(m)
            if m.tmdb_id in meta:
                love_origin.setdefault(m.tmdb_id, sid)

    cutoff = _years_before(today, cfg.new_window_years).isoformat()
    top_keywords = sorted(
        ((kid, w) for kid, w in weights.keywords.items() if w > 0),
        key=lambda kv: (-kv[1], kv[0]),
    )[:TOP_KEYWORDS]
    for kid, _ in top_keywords:
        try:
            found = tmdb.discover_with_keyword(kid, min_votes=GEM_MIN_VOTES, page=page)
        except TmdbError as e:
            log.warning("TMDB keyword %s skipped: %s", kid, e)
        else:
            any_ok = True
            for m in found:
                keep(m)
        try:
            found = tmdb.discover_with_keyword(
                kid, min_votes=NEW_MIN_VOTES, released_after=cutoff, page=page
            )
        except TmdbError as e:
            log.warning("TMDB keyword %s (new window) skipped: %s", kid, e)
        else:
            any_ok = True
            for m in found:
                keep(m)

    if not any_ok:
        return None
    return meta, excluded, love_origin


def gather_mood(
    tmdb: Tmdb,
    query: MoodQuery,
    excluded_tmdb: set[int],
    page: int = 1,
) -> dict[int, TmdbMovie] | None:
    """Gather candidates for a mood: anchor recommendations plus constrained discover."""
    meta: dict[int, TmdbMovie] = {}
    any_ok = False

    def keep(movies: list[TmdbMovie]) -> None:
        for m in movies:
            if m.tmdb_id not in excluded_tmdb:
                meta.setdefault(m.tmdb_id, m)

    genre_ids = tuple(GENRES[g] for g in query.genres if g in GENRES)
    keyword_ids = tuple(kid for kid, _ in query.keywords)
    year_from = query.era[0] if query.era else None
    year_to = query.era[1] if query.era else None
    sort_by = "vote_count.desc" if query.popularity == "classic" else "popularity.desc"
    min_votes = 200 if query.popularity == "classic" else 50

    variant_calls: list[dict] = []
    if genre_ids or keyword_ids or query.era:
        if genre_ids and keyword_ids:
            variant_calls.append(dict(
                genre_ids=genre_ids, year_from=year_from, year_to=year_to,
                countries=query.countries, runtime_max=query.runtime_max, sort_by=sort_by, min_votes=min_votes,
            ))
        variant_calls.append(dict(
            genre_ids=genre_ids, keyword_ids=keyword_ids, year_from=year_from, year_to=year_to,
            countries=query.countries, runtime_max=query.runtime_max, sort_by=sort_by, min_votes=min_votes,
        ))
    elif query.countries or query.runtime_max:
        variant_calls.append(dict(
            countries=query.countries, runtime_max=query.runtime_max, sort_by=sort_by, min_votes=min_votes,
        ))
    anchor_ids = query.anchor_ids[:5]
    pages = range(1, DISCOVER_PAGES + 1)
    if not anchor_ids and not variant_calls:
        return None

    def anchor(anchor_id: int) -> list[TmdbMovie] | None:
        try:
            return tmdb.recommendations(anchor_id, page)
        except TmdbError as e:
            log.warning("TMDB anchor %s skipped: %s", anchor_id, e)
            return None

    def discover(call: dict, p: int) -> list[TmdbMovie] | None:
        try:
            return tmdb.discover_mood(**call, page=p)
        except TmdbError as e:
            log.warning("TMDB mood discover skipped: %s", e)
            return None

    workers = min(META_WORKERS, len(anchor_ids) + len(variant_calls) * len(pages))
    with ThreadPoolExecutor(max_workers=workers) as executor:
        anchor_futures = [executor.submit(anchor, a) for a in anchor_ids]
        variant_futures = [[executor.submit(discover, call, p) for p in pages] for call in variant_calls]

    # Merge in the old sequential order; a failed page drops that variant's later pages, as the loop's break did.
    for future in anchor_futures:
        if (found := future.result()) is not None:
            any_ok = True
            keep(found)
    for futures in variant_futures:
        for future in futures:
            if (found := future.result()) is None:
                break
            any_ok = True
            keep(found)
    if not any_ok:
        return None
    return meta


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
