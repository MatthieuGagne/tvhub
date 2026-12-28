import dataclasses

import pytest

from fake_embedder import FakeEmbedder
from movielens_fixture import write_zip
from stub_tmdb import StubTmdb
from test_recommend import make_details
from tvhub import db, library
from tvhub.reco import artifacts as art
from tvhub.reco.build import build


def fixture(tmp_path):
    ratings = []
    for user in range(40):
        pair = (1, 2) if user < 20 else (3, 4)
        ratings += [(user, pair[0], 5.0), (user, pair[1], 4.5)]
    zip_path = write_zip(tmp_path / "ml.zip", ratings, {1: 101, 2: 102, 3: 103, 4: 104})
    tmdb = StubTmdb()
    for tmdb_id, kw in ((101, "zombie"), (102, "zombie"), (103, "romance"), (104, "romance"), (900, "zombie")):
        d = make_details(tmdb_id, f"F{tmdb_id}", 2000, keywords=((hash(kw) % 1000, kw),))
        tmdb.movies[tmdb_id] = d
    conn = db.connect(tmp_path / "b.db")
    # 900 is a recent film tvhub already knows (tmdb_meta) but MovieLens does not
    library.put_tmdb_meta(conn, [library.FilmMeta.from_details(tmdb.movies[900])], "2026-12-01T00:00:00+00:00")
    conn.commit()
    return conn, tmdb, zip_path


def test_build_writes_crowd_and_content_and_activates(tmp_path):
    conn, tmdb, zip_path = fixture(tmp_path)
    try:
        report = build(conn, tmdb, FakeEmbedder(), zip_path, "2026-12-27T00:00:00+00:00", min_ratings=10, k=1, lam=1.0)
        assert art.active_version(conn) == report.version
        assert report.crowd_films == 4 and report.content_films == 5
        again = build(conn, tmdb, FakeEmbedder(), zip_path, "2026-12-28T00:00:00+00:00", min_ratings=10, k=1, lam=1.0)
        assert again.version == report.version
        crowd, content = art.neighbors(conn, 101)
        assert crowd[0][0] == 102
        assert content[0][0] in (102, 900)
        crowd900, content900 = art.neighbors(conn, 900)
        assert crowd900 == [] and content900[0][0] in (101, 102)
    finally:
        conn.close()


def test_rebuild_skips_films_tmdb_recently_had_nothing_for(tmp_path):
    conn, tmdb, zip_path = fixture(tmp_path)
    tmdb.movies.pop(104)  # deleted on TMDB: 404
    tmdb.movies[103] = dataclasses.replace(tmdb.movies[103], overview=None)
    asked = []
    details = tmdb.details
    tmdb.details = lambda i: asked.append(i) or details(i)
    try:
        for now in ("2026-12-20T00:00:00+00:00", "2026-12-27T00:00:00+00:00"):
            build(conn, tmdb, FakeEmbedder(), zip_path, now, min_ratings=10, k=1, lam=1.0)
        assert asked.count(103) == 1 and asked.count(104) == 1
        build(conn, tmdb, FakeEmbedder(), zip_path, "2027-02-01T00:00:00+00:00", min_ratings=10, k=1, lam=1.0)
        assert asked.count(103) == 2 and asked.count(104) == 2  # rechecked after 30 days
    finally:
        conn.close()


def test_failed_build_keeps_previous_version(tmp_path):
    conn, tmdb, zip_path = fixture(tmp_path)
    try:
        first = build(conn, tmdb, FakeEmbedder(), zip_path, "2026-12-20T00:00:00+00:00", min_ratings=10, k=1, lam=1.0)

        class Broken:
            def embed(self, texts):
                raise RuntimeError("model gone")

        with pytest.raises(RuntimeError):
            build(conn, tmdb, Broken(), zip_path, "2026-12-27T00:00:00+00:00", min_ratings=10, k=1, lam=1.0)
        assert art.active_version(conn) == first.version
        assert art.neighbors(conn, 101) is not None
    finally:
        conn.close()
