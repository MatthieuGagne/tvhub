from contextlib import contextmanager

import numpy as np

from fake_embedder import FakeEmbedder
from stub_tmdb import StubTmdb
from test_recommend import make_details
from tvhub import db
from tvhub.reco import artifacts as art
from tvhub.reco.embed import film_text
from tvhub.reco.neighbors import Neighbors
from tvhub.tmdb import TmdbMovie


def setup(tmp_path, embedder_factory):
    path = tmp_path / "n.db"
    tmdb = StubTmdb()
    for tmdb_id, kw in ((101, "zombie"), (102, "romance"), (900, "zombie")):
        tmdb.movies[tmdb_id] = make_details(tmdb_id, f"F{tmdb_id}", 2000, keywords=((1, kw),))
    conn = db.connect(path)
    v = art.create_version(conn, "2026-12-01T00:00:00+00:00")
    vecs = FakeEmbedder().embed([film_text(make_details(i, "x", 2000, keywords=((1, kw),)))
                                 for i, kw in ((101, "zombie"), (102, "romance"))])
    art.write_embeddings(conn, v, [(101, art.pack_vector(vecs[0])), (102, art.pack_vector(vecs[1]))])
    art.write_neighbors(conn, v, [(101, art.pack_neighbors(np.array([555]), np.array([0.9])), None)])
    art.activate(conn, v)
    conn.close()

    @contextmanager
    def session():
        c = db.connect(path)
        try:
            yield c
        finally:
            c.close()

    return Neighbors(session, tmdb, embedder_factory), tmdb


def test_stored_crowd_and_on_demand_content(tmp_path):
    nb, _ = setup(tmp_path, FakeEmbedder)
    got = nb.for_film(101)
    assert got.crowd[0][0] == 555
    assert got.content[0][0] == 102  # the only other stored embedding


def test_brand_new_film_gets_content_and_tmdb_crowd_once(tmp_path):
    fake = FakeEmbedder()
    nb, tmdb = setup(tmp_path, lambda: fake)
    tmdb.recs[900] = [TmdbMovie(101, "F101", 2000), TmdbMovie(102, "F102", 2000)]
    first = nb.for_film(900)
    assert first.content[0][0] == 101  # shares "zombie"
    assert [i for i, _ in first.crowd] == [101, 102]
    calls = fake.calls
    nb.for_film(900)
    assert fake.calls == calls  # saved: not embedded again


def test_embedder_failure_degrades_to_empty_content(tmp_path):
    def broken():
        raise RuntimeError("no model")

    nb, _ = setup(tmp_path, broken)
    got = nb.for_film(900)
    assert got.content == []


def test_no_active_version_is_empty(tmp_path):
    path = tmp_path / "empty.db"
    db.connect(path).close()

    @contextmanager
    def session():
        c = db.connect(path)
        try:
            yield c
        finally:
            c.close()

    got = Neighbors(session, StubTmdb(), FakeEmbedder).for_film(1)
    assert got.crowd == [] and got.content == []
