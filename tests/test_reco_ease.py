import numpy as np

from movielens_fixture import write_zip
from tvhub.reco.ease import ease_neighbors, load_movielens


def two_clusters(tmp_path):
    ratings = []
    for user in range(40):
        pair = (1, 2) if user < 20 else (3, 4)
        ratings += [(user, pair[0], 5.0), (user, pair[1], 4.5)]
        ratings.append((user, 5, 2.0))  # film 5: only low ratings → no positives
    links = {1: 101, 2: 102, 3: 103, 4: 104, 5: 105}
    return write_zip(tmp_path / "ml.zip", ratings, links)


def test_load_keeps_positives_and_maps_to_tmdb(tmp_path):
    inter = load_movielens(two_clusters(tmp_path), min_ratings=10)
    assert sorted(inter.tmdb_ids.tolist()) == [101, 102, 103, 104]
    assert inter.matrix.shape == (40, 4)
    assert inter.matrix.sum() == 80


def test_min_ratings_and_max_items_filter(tmp_path):
    inter = load_movielens(two_clusters(tmp_path), min_ratings=10, max_items=2)
    assert len(inter.tmdb_ids) == 2


def test_ease_pairs_co_rated_films(tmp_path):
    inter = load_movielens(two_clusters(tmp_path), min_ratings=10)
    idx, score = ease_neighbors(inter.matrix, lam=1.0, k=1)
    ids = inter.tmdb_ids
    pairs = {int(ids[i]): int(ids[idx[i, 0]]) for i in range(len(ids))}
    assert pairs == {101: 102, 102: 101, 103: 104, 104: 103}
    assert np.all(score[:, 0] > 0)
