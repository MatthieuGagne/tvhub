"""`tvhub reco`: v3 recommendation model tooling (evaluation, weekly artifact build)."""

import argparse
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .. import db, library
from ..config import Config
from ..library import FilmMeta
from ..reco import artifacts
from ..reco.build import build
from ..reco.ease import download_movielens
from ..reco.embed import FastEmbedder
from ..reco.evaluate import HistoryFilm, evaluate, pool_overlap, v2_scorer
from .common import make_tmdb


def register(sub: argparse._SubParsersAction) -> None:
    reco = sub.add_parser("reco", help="recommendation model tooling")
    rsub = reco.add_subparsers(dest="reco_cmd", required=True)
    rsub.add_parser("eval", help="score the engine on your rated diary").set_defaults(func=_eval)
    b = rsub.add_parser("build", help="weekly job: build crowd and content neighbours")
    b.add_argument("--movielens", type=Path, help="local ml-32m.zip (default: download)")
    b.set_defaults(func=_build)


def load_history(conn: sqlite3.Connection) -> list[HistoryFilm]:
    rows = library.rated_history(conn)
    metas = library.get_tmdb_meta(conn, [r["tmdb_id"] for r in rows], library.STUB_FETCHED_AT)
    return [
        HistoryFilm(metas[r["tmdb_id"]], r["rating"], bool(r["liked"]), bool(r["abandoned"]))
        for r in rows
        if r["tmdb_id"] in metas
    ]


def load_catalog(conn: sqlite3.Connection) -> list[FilmMeta]:
    """Negatives come from the MovieLens catalog, not tmdb_meta, which grows with every build and lookup."""
    ids = artifacts.crowd_catalog(conn)
    if not ids:
        raise SystemExit("error: no active reco version; run `tvhub reco build` first")
    metas = library.get_tmdb_meta(conn, ids, library.STUB_FETCHED_AT)
    return [metas[i] for i in ids if i in metas]


def _eval(config: Config, args: argparse.Namespace) -> None:
    conn = db.connect(config.db_path, config.turso)
    try:
        history = load_history(conn)
        catalog = load_catalog(conn)
        refills = library.refill_candidates(conn)
    finally:
        conn.close()
    m = evaluate(history, catalog, v2_scorer)
    overlap = pool_overlap(refills)
    print(f"v2 baseline — {m.positives} held-out hits (5-fold, 100 sampled unseen films each)")
    print(f"  hit rate@10   {m.hit_rate:.3f}")
    print(f"  NDCG@10       {m.ndcg:.3f}")
    print(f"  deep cuts     {m.deep_cut_share:.3f}")
    print(f"  coverage      {m.coverage:.3f}")
    if overlap is None:
        print(f"  pool overlap  n/a ({len(refills)} refill(s) logged, need 2)")
    else:
        print(f"  pool overlap  {overlap:.3f} (last {len(refills)} refills)")


def _build(config: Config, args: argparse.Namespace) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    conn = db.connect(config.db_path, config.turso)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = args.movielens or download_movielens(Path(tmp) / "ml-32m.zip")
            report = build(conn, make_tmdb(config), FastEmbedder(), path, now)
    finally:
        conn.close()
    print(f"version {report.version}: {report.crowd_films} crowd, {report.content_films} content, "
          f"{report.fetched} fetched from TMDB")
