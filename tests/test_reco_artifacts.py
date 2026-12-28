import numpy as np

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


def test_activate_switches_and_prunes(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        v1 = art.create_version(conn, "2026-12-01T00:00:00+00:00")
        art.write_neighbors(conn, v1, [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)])
        art.activate(conn, v1)
        v2 = art.create_version(conn, "2026-12-08T00:00:00+00:00")
        art.write_neighbors(conn, v2, [(1, art.pack_neighbors(np.array([3]), np.array([0.7])), None)])
        assert art.neighbors(conn, 1)[0][0][0] == 2  # v1 still active while v2 is written
        art.activate(conn, v2)
        assert art.active_version(conn) == v2
        assert art.neighbors(conn, 1)[0][0][0] == 3
        assert conn.execute("SELECT COUNT(*) FROM film_neighbor").fetchone()[0] == 1
        assert art.neighbors(conn, 99) is None
    finally:
        conn.close()


def test_on_demand_content_keeps_crowd(tmp_path):
    conn = db.connect(tmp_path / "a.db")
    try:
        v = art.create_version(conn, "2026-12-01T00:00:00+00:00")
        art.write_neighbors(conn, v, [(1, art.pack_neighbors(np.array([2]), np.array([0.5])), None)])
        art.activate(conn, v)
        vec = art.pack_vector(np.ones(384, dtype=np.float32))
        art.put_content_neighbors(conn, v, 1, art.pack_neighbors(np.array([4]), np.array([0.8])), vec)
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
