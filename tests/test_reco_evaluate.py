from tvhub.library import FilmMeta
from tvhub.reco.evaluate import evaluate, folds, pool_overlap, v2_scorer
from tvhub.taste import DiaryFilm


def meta(tmdb_id: int, *, kw: int = 1, votes: int = 5000) -> FilmMeta:
    return FilmMeta(tmdb_id, ((9, "Dir"),), (), ((kw, f"k{kw}"),), ("Horror",), "1990-01-01", 7.0, votes)


def film(tmdb_id: int, rating: float, **kw) -> DiaryFilm:
    return DiaryFilm(meta(tmdb_id, **kw), rating, False)


def test_folds_hold_out_every_film_once_and_never_train_on_it():
    history = [film(i, 4.0) for i in range(1, 13)]
    split = folds(history, k=5)
    held = [f.meta.tmdb_id for _, holdout in split for f in holdout]
    assert sorted(held) == list(range(1, 13))
    assert all(not {f.meta.tmdb_id for f in tr} & {f.meta.tmdb_id for f in ho} for tr, ho in split)
    assert split == folds(list(reversed(history)), k=5)


def test_oracle_hits_everything_deterministically():
    history = [film(1, 4.0), film(2, 5.0, votes=500), film(3, 2.0)]
    catalog = [meta(100 + i) for i in range(50)]
    liked = {1, 2}

    def oracle(train):
        return lambda candidates: {m.tmdb_id: (1.0 if m.tmdb_id in liked else 0.0) for m in candidates}

    m = evaluate(history, catalog, oracle, negatives=20)
    assert (m.hit_rate, m.ndcg, m.deep_cut_share, m.positives) == (1.0, 1.0, 0.5, 2)
    assert m == evaluate(history, catalog, oracle, negatives=20)


def test_constant_scorer_cannot_hit_by_tie():
    history = [film(1, 4.0), film(2, 4.0)]
    m = evaluate(history, [meta(100 + i) for i in range(50)], lambda tr: lambda cs: {}, negatives=20)
    assert m.hit_rate == 0.0 and m.ndcg == 0.0 and m.positives == 2


def test_v2_scorer_prefers_shared_keywords():
    scores = v2_scorer([film(1, 5.0, kw=7)])([meta(50, kw=7), meta(51, kw=8)])
    assert scores[50] > scores[51]


def test_pool_overlap():
    assert pool_overlap([[1, 2], [2, 3], [3, 4]]) == (1 / 3 + 1 / 3) / 2
    assert pool_overlap([[1]]) is None
