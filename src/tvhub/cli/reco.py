"""`tvhub reco`: v3 recommendation model tooling (evaluation, weekly artifact build)."""

import argparse
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .. import db, wiring
from ..config import Config


def register(sub: argparse._SubParsersAction) -> None:
    reco = sub.add_parser("reco", help="recommendation model tooling")
    rsub = reco.add_subparsers(dest="reco_cmd", required=True)
    rsub.add_parser("eval", help="score the engine on your rated diary").set_defaults(func=_eval)
    b = rsub.add_parser("build", help="weekly job: build crowd and content neighbours")
    b.add_argument("--movielens", type=Path, help="local ml-32m.zip (default: download)")
    b.set_defaults(func=_build)


def _eval(config: Config, args: argparse.Namespace) -> None:
    from .. import library
    from ..reco.evaluate import (
        K,
        NEGATIVES,
        N_FOLDS,
        evaluate,
        load_catalog,
        load_history,
        pool_overlap,
        v2_scorer,
    )

    target = wiring.database(config, sandbox=args.sandbox)
    conn = db.connect(target.path, target.turso)
    try:
        history = load_history(conn)
        catalog = load_catalog(conn)
        refills = library.refill_candidates(conn)
    finally:
        conn.close()
    m = evaluate(history, catalog, v2_scorer)
    overlap = pool_overlap(refills)
    print(f"v2 baseline — {m.positives} held-out hits ({N_FOLDS}-fold, {NEGATIVES} sampled unseen films each)")
    print(f"  hit rate@{K}   {m.hit_rate:.3f}")
    print(f"  NDCG@{K}       {m.ndcg:.3f}")
    print(f"  deep cuts     {m.deep_cut_share:.3f}")
    print(f"  coverage      {m.coverage:.3f}")
    if overlap is None:
        print(f"  pool overlap  n/a ({len(refills)} refill(s) logged, need 2)")
    else:
        print(f"  pool overlap  {overlap:.3f} (last {len(refills)} refills)")


def _build(config: Config, args: argparse.Namespace) -> None:
    from ..reco.build import build
    from ..reco.ease import download_movielens
    from ..reco.embed import FastEmbedder

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    target = wiring.database(config, sandbox=args.sandbox)
    conn = db.connect(target.path, target.turso)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = args.movielens or download_movielens(Path(tmp) / "ml-32m.zip")
            report = build(conn, wiring.tmdb(config), FastEmbedder(), path, now)
    finally:
        conn.close()
    print(f"version {report.version}: {report.crowd_films} crowd, {report.content_films} content, "
          f"{report.fetched} fetched from TMDB")
