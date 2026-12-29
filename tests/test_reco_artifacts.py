import json
import sqlite3

import numpy as np
import pytest

from tvhub import db, library
from tvhub.library import FilmMeta
from tvhub.reco import artifacts as art


def test_neighbor_blob_round_trip():
    blob = art.pack_neighbors(np.array([5, 7]), np.array([0.9, 0.25]))
    assert len(blob) == 12
    got = art.unpack_neighbors(blob)
    assert [i for i, _ in got] == [5, 7]
    assert abs(got[0][1] - 0.9) < 1e-3
    assert art.unpack_neighbors(None) == []


def test_vector_round_trip():
    v = np.linspace(-1, 1, 384, dtype=np.float32)
    assert np.allclose(art.unpack_vector(art.pack_vector(v)), v, atol=1e-3)


def test_put_and_get_embeddings_round_trip(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        vectors = {
            1: np.linspace(-1, 1, art.DIMS, dtype=np.float32),
            2: np.zeros(art.DIMS, dtype=np.float32),
        }
        art.put_embeddings(conn, vectors)
        got = art.get_embeddings(conn, [1, 2, 3])
        assert set(got) == {1, 2}
        assert got[1].dtype == np.float32
        assert np.allclose(got[1], vectors[1], atol=1e-3)
        assert np.allclose(got[2], vectors[2])
        assert art.get_embeddings(conn, []) == {}
    finally:
        conn.close()


def test_apply_updates_only_on_change_and_deletes_removed(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        v1 = art.apply(
            conn,
            [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)],
            [(1, art.pack_vector(np.ones(384, dtype=np.float32)))],
            "2026-12-01T00:00:00+00:00",
        )
        assert art.active_version(conn) == v1
        assert art.neighbors(conn, 1)[0][0][0] == 2

        same = art.apply(
            conn,
            [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)],
            [(1, art.pack_vector(np.ones(384, dtype=np.float32)))],
            "2026-12-08T00:00:00+00:00",
        )
        assert same == v1

        v2 = art.apply(
            conn,
            [(1, art.pack_neighbors(np.array([3]), np.array([0.7])), None)],
            [(1, art.pack_vector(np.ones(384, dtype=np.float32)))],
            "2026-12-08T00:00:00+00:00",
        )
        assert v2 != v1
        assert art.active_version(conn) == v2
        assert art.neighbors(conn, 1)[0][0][0] == 3
        assert art.neighbors(conn, 99) is None

        art.apply(conn, [], [], "2026-12-15T00:00:00+00:00")
        assert art.neighbors(conn, 1) is None
        assert conn.execute("SELECT COUNT(*) FROM film_embedding").fetchone()[0] == 0
    finally:
        conn.close()


def test_apply_rolls_back_when_a_write_fails(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        v1 = art.apply(
            conn,
            [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)],
            [(1, art.pack_vector(np.ones(384, dtype=np.float32)))],
            "2026-12-01T00:00:00+00:00",
        )
        with pytest.raises(sqlite3.IntegrityError):
            art.apply(
                conn,
                [(1, art.pack_neighbors(np.array([3]), np.array([0.7])), None)],
                [(1, None)],
                "2026-12-08T00:00:00+00:00",
            )
        assert art.active_version(conn) == v1
        assert art.neighbors(conn, 1)[0][0][0] == 2
    finally:
        conn.close()


def test_on_demand_content_keeps_crowd(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        art.apply(
            conn,
            [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)],
            [],
            "2026-12-01T00:00:00+00:00",
        )
        vec = art.pack_vector(np.ones(384, dtype=np.float32))
        art.put_content_neighbors(conn, 1, art.pack_neighbors(np.array([4]), np.array([0.8])), vec)
        crowd, content = art.neighbors(conn, 1)
        assert crowd[0][0] == 2 and content[0][0] == 4
        ids, matrix = art.all_embeddings(conn)
        assert ids.tolist() == [1] and matrix.shape == (1, 384)
    finally:
        conn.close()


def test_tmdb_meta_round_trips_overview(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        m = FilmMeta(1, (), (), (), (), None, 7.0, 10, overview="A siege.")
        library.put_tmdb_meta(conn, [m], "2026-12-27T00:00:00+00:00")
        assert library.get_tmdb_meta(conn, [1], "2000-01-01")[1].overview == "A siege."
    finally:
        conn.close()


def test_model_round_trips_with_active_version_and_ignores_stale(tmp_path):
    conn = db.connect(tmp_path / "m.db")
    try:
        v1 = art.apply(conn, [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)], [], "2026-12-01T00:00:00+00:00")
        assert art.active_model(conn) is None
        art.put_model(conn, v1, "model-v1", {"ndcg": 0.3}, "2026-12-01T00:00:00+00:00")
        row = art.active_model(conn)
        assert row["model"] == "model-v1" and json.loads(row["metrics"]) == {"ndcg": 0.3}
        # new neighbour version with no model yet: the previous model stays active
        v2 = art.apply(conn, [(1, art.pack_neighbors(np.array([3]), np.array([0.9])), None)], [], "2026-12-08T00:00:00+00:00")
        assert v2 != v1
        assert art.active_model(conn)["version"] == v1
        art.put_model(conn, v2, "model-v2", {"ndcg": 0.4}, "2026-12-08T00:00:00+00:00")
        assert art.active_model(conn)["model"] == "model-v2"
    finally:
        conn.close()
