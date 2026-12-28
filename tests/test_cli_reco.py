from datetime import date

from tvhub import db, library
from tvhub.cli import main
from tvhub.library import FilmMeta
from tvhub.models import LogRequest


def test_reco_eval_prints_metrics(tmp_path, capsys, monkeypatch):
    path = tmp_path / "t.db"
    conn = db.connect(path)
    try:
        with conn:
            metas = []
            for i, (rating, day) in enumerate([(4.0, date(2026, 1, 1)), (4.0, date(2026, 12, 20))]):
                fid = library.find_or_create_film(conn, title=f"F{i}", year=1990, tmdb_id=i + 1)
                library.add_diary_entry(conn, fid, LogRequest(watched_date=day, rating=rating), origin="app")
            for tmdb_id in range(1, 40):
                metas.append(FilmMeta(tmdb_id, (), (), ((tmdb_id % 3, "k"),), (), "1990-01-01", 7.0, 900))
            library.put_tmdb_meta(conn, metas, "2026-12-27T00:00:00+00:00")
    finally:
        conn.close()
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'db_path = "{path.as_posix()}"\n')
    monkeypatch.setattr("tvhub.cli.reco.today", lambda: date(2026, 12, 27))
    main(["--config", str(cfg), "reco", "eval"])
    out = capsys.readouterr().out
    assert "1 held-out hits" in out
    assert "hit rate@10" in out and "NDCG@10" in out

