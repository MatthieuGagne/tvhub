from tvhub.reco.evaluate import Metrics
from tvhub.reco.features import FEATURE_NAMES
from tvhub.reco.ranker import gate, predict, ranker_scorer, train
from test_reco_evaluate import film, meta


def test_train_predict_learns_a_signal():
    rows = [([1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), 1, 1.0) for _ in range(20)]
    rows += [([0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2), 0, 1.0) for _ in range(20)]
    booster = train(rows)
    p = predict(booster, [[1.0, 0.0] + [0.0] * (len(FEATURE_NAMES) - 2), [0.0, 1.0] + [0.0] * (len(FEATURE_NAMES) - 2)])
    assert p[0] > p[1]


def test_gate_requires_ndcg_up_and_hit_rate_not_down():
    v2 = Metrics(0.487, 0.298, 0.2, 0.1, 100)
    assert gate(Metrics(0.487, 0.310, 0.2, 0.1, 100), v2, None)[0]
    assert not gate(Metrics(0.480, 0.310, 0.2, 0.1, 100), v2, None)[0]
    assert not gate(Metrics(0.500, 0.298, 0.2, 0.1, 100), v2, None)[0]
    active = Metrics(0.500, 0.320, 0.2, 0.1, 100)
    assert not gate(Metrics(0.490, 0.330, 0.2, 0.1, 100), v2, active)[0]


def test_ranker_scorer_returns_probabilities_in_0_1():
    history = [film(1, 5.0, kw=7), film(2, 1.0, kw=8), film(3, 5.0, kw=7), film(4, 1.0, kw=8)]
    catalog = [meta(i, kw=7) for i in range(50, 70)]
    scorer = ranker_scorer(history, lambda _i: None, this_year=2026, catalog=catalog)
    scores = scorer([meta(50, kw=7), meta(51, kw=8)])
    assert set(scores) == {50, 51} and all(0.0 <= v <= 1.0 for v in scores.values())
