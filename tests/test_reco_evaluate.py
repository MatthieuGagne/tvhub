from datetime import date

from tvhub.library import FilmMeta
from tvhub.reco.evaluate import (
    HistoryFilm, Metrics, evaluate, pool_overlap, split_holdout, v2_scorer,
)


def meta(tmdb_id: int, *, kw: int = 1, votes: int = 5000) -> FilmMeta:
    return FilmMeta(tmdb_id, ((9, "Dir"),), (), ((kw, f"k{kw}"),), ("Horror",), "1990-01-01", 7.0, votes)


def film(tmdb_id: int, rating: float, watched: str, **kw) -> HistoryFilm:
    return HistoryFilm(meta(tmdb_id, **kw), rating, False, False, watched)


def test_split_holdout_uses_last_90_days():
    old, new = film(1, 4.0, "2026-01-01"), film(2, 4.0, "2026-11-01")
    train, holdout = split_holdout([old, new], date(2026, 12, 27))
    assert train == [old] and holdout == [new]


def test_perfect_scorer_hits_everything_and_random_negatives_are_seeded():
    history = [film(1, 4.0, "2026-01-01"), film(2, 5.0, "2026-12-01", votes=500)]
    catalog = [meta(100 + i) for i in range(50)]

    def oracle(train, candidates):
        return {m.tmdb_id: (1.0 if m.tmdb_id == 2 else 0.0) for m in candidates}

    m = evaluate(history, catalog, oracle, date(2026, 12, 27), negatives=20)
    assert m == Metrics(hit_rate=1.0, ndcg=1.0, deep_cut_share=1.0, coverage=m.coverage, positives=1)
    assert m == evaluate(history, catalog, oracle, date(2026, 12, 27), negatives=20)


def test_worst_scorer_misses():
    history = [film(1, 4.0, "2026-01-01"), film(2, 4.0, "2026-12-01")]
    catalog = [meta(100 + i) for i in range(50)]

    def anti(train, candidates):
        return {m.tmdb_id: (-1.0 if m.tmdb_id == 2 else 0.0) for m in candidates}

    m = evaluate(history, catalog, anti, date(2026, 12, 27), negatives=20)
    assert m.hit_rate == 0.0 and m.ndcg == 0.0


def test_holdout_misses_are_not_scored_as_hits():
    history = [film(1, 4.0, "2026-01-01"), film(2, 2.0, "2026-12-01")]
    m = evaluate(history, [meta(100)], v2_scorer, date(2026, 12, 27), negatives=1)
    assert m.positives == 0 and m.hit_rate == 0.0


def test_v2_scorer_prefers_shared_keywords():
    train = [film(1, 5.0, "2026-01-01", kw=7)]
    scores = v2_scorer(train, [meta(50, kw=7), meta(51, kw=8)])
    assert scores[50] > scores[51]


def test_pool_overlap():
    assert pool_overlap([[1, 2], [2, 3], [3, 4]]) == (1 / 3 + 1 / 3) / 2
    assert pool_overlap([[1]]) is None

