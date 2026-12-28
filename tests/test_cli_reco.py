from datetime import date

import numpy as np
import pytest

from tvhub import db, library
from tvhub.cli import main
from tvhub.library import FilmMeta
from tvhub.models import LogRequest
from tvhub.reco import artifacts


def _setup(tmp_path, refills, *, build=True):
    path = tmp_path / "t.db"
    conn = db.connect(path)
    try:
        with conn:
            for i, rating in enumerate([4.0, 4.0, 2.0]):
                fid = library.find_or_create_film(conn, title=f"F{i}", year=1990, tmdb_id=i + 1)
                library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 12, 20), rating=rating), origin="app")
            metas = [FilmMeta(t, (), (), ((t % 3, "k"),), (), "1990-01-01", 7.0, 900) for t in range(1, 40)]
            library.put_tmdb_meta(conn, metas, "2026-12-27T00:00:00+00:00")
            if build:
                # Films 30-39 have metadata but no crowd neighbours: outside the eval catalog.
                version = artifacts.create_version(conn, "2026-12-27T00:00:00+00:00")
                blob = artifacts.pack_neighbors(np.array([1]), np.array([1.0]))
                artifacts.write_neighbors(conn, version, [(t, blob if t < 30 else None, None) for t in range(1, 40)])
                artifacts.activate(conn, version)
            for ids in refills:
                library.log_refill(conn, "2026-12-27T00:00:00+00:00", ids)
    finally:
        conn.close()
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'db_path = "{path.as_posix()}"\n')
    return cfg


def test_reco_eval_reports_hits_and_refill_overlap(tmp_path, capsys):
    main(["--config", str(_setup(tmp_path, [[1, 2], [2, 3]])), "reco", "eval"])
    out = capsys.readouterr().out
    assert "2 held-out hits" in out
    assert "pool overlap  0.333 (last 2 refills)" in out


def test_reco_eval_samples_only_the_crowd_catalog(tmp_path):
    conn = db.connect(_setup(tmp_path, []).with_name("t.db"))
    try:
        assert artifacts.crowd_catalog(conn) == list(range(1, 30))
    finally:
        conn.close()


def test_reco_eval_needs_an_active_version(tmp_path):
    with pytest.raises(SystemExit, match="reco build"):
        main(["--config", str(_setup(tmp_path, [], build=False)), "reco", "eval"])


def test_reco_eval_pool_overlap_needs_two_refills(tmp_path, capsys):
    main(["--config", str(_setup(tmp_path, [[1, 2]])), "reco", "eval"])
    assert "pool overlap  n/a (1 refill(s) logged, need 2)" in capsys.readouterr().out
