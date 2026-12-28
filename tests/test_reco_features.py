import math
import random
from tvhub.library import FilmMeta
from tvhub.reco import evaluate, labels
from tvhub.reco.features import (
    FEATURE_NAMES,
    Profile,
    film_features,
    sampled_training_rows,
    training_rows,
    training_rows_from_labelled,
)
from tvhub.taste import DiaryFilm


def meta(tmdb_id, *, kw=1, director=(9, "D"), genres=("Horror",), year="1990-01-01", votes=5000, avg=7.0):
    return FilmMeta(tmdb_id, (director,), (), ((kw, f"k{kw}"),), genres, year, avg, votes)


def test_missing_neighbors_are_nan_and_feature_order_is_fixed():
    p = Profile.from_films([])
    row = film_features(meta(1), p, None, this_year=2026)
    assert len(row) == len(FEATURE_NAMES)
    assert all(math.isnan(row[i]) for i in range(8))
    assert row[FEATURE_NAMES.index("age_years")] == 36


def test_crowd_affinity_uses_positives_and_negatives():
    p = Profile.from_films([DiaryFilm(meta(10), 5.0, False), DiaryFilm(meta(20), 1.5, False)])
    neighbors = ([(10, 0.8), (20, 0.3)], [])
    row = film_features(meta(99), p, neighbors, this_year=2026)
    idx = {n: i for i, n in enumerate(FEATURE_NAMES)}
    assert row[idx["crowd_pos_max"]] == 0.8 and row[idx["crowd_pos_mean"]] == 0.8
    assert row[idx["crowd_neg_max"]] == 0.3 and row[idx["crowd_neg_mean"]] == 0.3


def test_leave_one_out_never_uses_own_rating():
    films = [DiaryFilm(meta(1), 5.0, False), DiaryFilm(meta(2), 1.5, False)]
    neighbors = {1: ([(2, 0.9)], []), 2: ([(1, 0.9)], [])}
    rows_a = training_rows(films, neighbors.get, this_year=2026)
    flipped = [DiaryFilm(meta(1), 1.0, False), DiaryFilm(meta(2), 1.5, False)]
    rows_b = training_rows(flipped, neighbors.get, this_year=2026)
    # film 1's own label changed but its own feature row must be identical
    assert rows_a[0][0] == rows_b[0][0] or all(
        (x != x and y != y) or x == y for x, y in zip(rows_a[0][0], rows_b[0][0])
    )
    assert rows_a[0][1:] == (1, 1.5) and rows_b[0][1:] == (0, 1.0)


def test_training_rows_from_labelled_keeps_leave_one_out_and_uses_full_profile_for_feedback():
    films = [DiaryFilm(meta(1), 5.0, False), DiaryFilm(meta(2), 2.0, False)]
    neighbors = {1: ([(2, 0.9)], []), 2: ([(1, 0.9)], [])}

    def neighbors_of(tmdb_id):
        return ([(1, 0.8)], []) if tmdb_id == 3 else neighbors.get(tmdb_id)

    labelled = [(meta(1), (1, 1.5)), (meta(2), (0, 1.0)), (meta(3), (0, 1.0))]
    rows = training_rows_from_labelled(labelled, films, neighbors_of, this_year=2026)
    assert rows[:2] == training_rows(films, neighbors_of, this_year=2026)
    feedback = rows[2]
    assert feedback[1:] == (0, 1.0)
    idx = {name: i for i, name in enumerate(FEATURE_NAMES)}
    assert feedback[0][idx["crowd_pos_max"]] == 0.8


def test_sampled_training_rows_adds_deterministic_unseen_negatives():
    films = [DiaryFilm(meta(1), 5.0, False), DiaryFilm(meta(2), 2.0, False)]
    labelled = [(f.meta, labels.diary_label(f)) for f in films]
    catalog = [meta(i) for i in range(1, 40)]
    asked = []

    def neighbors_of(tmdb_id):
        asked.append(tmdb_id)
        return ([(1, 0.5), (2, 0.3)], [(1, 0.4), (2, 0.2)])

    rows = sampled_training_rows(labelled, films, catalog, neighbors_of, this_year=2026)
    assert len(rows) == len(labelled) * (1 + 3)
    assert all(row[1:] == (0, 1.0) for row in rows[len(labelled):])
    sampled_ids = asked[-6:]
    assert len(set(sampled_ids)) == 6 and not set(sampled_ids) & {1, 2}
    asked.clear()
    again = sampled_training_rows(labelled, films, catalog, neighbors_of, this_year=2026)
    assert again == rows and asked[-6:] == sampled_ids
    # Default seed must not replay evaluate's first negative sample over the same pool.
    eval_pool = sorted(m.tmdb_id for m in catalog if m.tmdb_id not in {1, 2})
    eval_first = random.Random(evaluate.SEED).sample(eval_pool, len(sampled_ids))
    assert not set(sampled_ids) & set(eval_first)
