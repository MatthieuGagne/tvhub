"""`tvhub reco`: v3 recommendation model tooling (evaluation, weekly artifact build)."""

import argparse
import sqlite3
from datetime import date

from .. import db, library
from ..config import Config
from ..library import FilmMeta
from ..reco.evaluate import HistoryFilm, evaluate, pool_overlap, v2_scorer

STALE_OK = "1970-01-01T00:00:00+00:00"


def today() -> date:
    return date.today()


def register(sub: argparse._SubParsersAction) -> None:
    reco = sub.add_parser("reco", help="recommendation model tooling")
    rsub = reco.add_subparsers(dest="reco_cmd", required=True)
    rsub.add_parser("eval", help="score the engine on your last 90 days").set_defaults(func=_eval)


def load_history(conn: sqlite3.Connection) -> list[HistoryFilm]:
    rows = library.rated_history(conn)
    metas = library.get_tmdb_meta(conn, [r["tmdb_id"] for r in rows], STALE_OK)
    return [
        HistoryFilm(metas[r["tmdb_id"]], r["rating"], bool(r["liked"]), bool(r["abandoned"]), r["last_watched"])
        for r in rows
        if r["tmdb_id"] in metas
    ]


def load_catalog(conn: sqlite3.Connection) -> list[FilmMeta]:
    ids = [r[0] for r in conn.execute("SELECT tmdb_id FROM tmdb_meta").fetchall()]
    return list(library.get_tmdb_meta(conn, ids, STALE_OK).values())


def _batches(conn: sqlite3.Connection, limit: int = 10) -> list[list[int]]:
    rows = conn.execute(
        "SELECT id FROM recommendation_batch WHERE status = 'ok' ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [
        [i[0] for i in conn.execute("SELECT film_id FROM recommendation_item WHERE batch_id = ?", (r["id"],))]
        for r in reversed(rows)
    ]


def _eval(config: Config, args: argparse.Namespace) -> None:
    conn = db.connect(config.db_path, config.turso)
    try:
        history = load_history(conn)
        catalog = load_catalog(conn)
        overlap = pool_overlap(_batches(conn))
    finally:
        conn.close()
    m = evaluate(history, catalog, v2_scorer, today())
    print(f"v2 baseline — {m.positives} held-out hits (last 90 days)")
    print(f"  hit rate@10   {m.hit_rate:.3f}")
    print(f"  NDCG@10       {m.ndcg:.3f}")
    print(f"  deep cuts     {m.deep_cut_share:.3f}")
    print(f"  coverage      {m.coverage:.3f}")
    print(f"  pool overlap  {overlap:.3f}" if overlap is not None else "  pool overlap  n/a")

