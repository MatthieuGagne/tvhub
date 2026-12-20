"""`tvhub letterboxd`: copy waiting diary entries to Letterboxd."""

import argparse
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager

from .. import db
from ..config import Config
from ..core import utcnow
from ..lbsync import LetterboxdSync
from .common import make_letterboxd


def register(sub: argparse._SubParsersAction) -> None:
    lb = sub.add_parser("letterboxd", help="Letterboxd sync")
    lsub = lb.add_subparsers(dest="letterboxd_cmd", required=True)
    sync = lsub.add_parser("sync", help="copy waiting diary entries to Letterboxd")
    sync.add_argument("--dry-run", action="store_true", help="list what would be copied")
    sync.set_defaults(func=_sync)
    lsub.add_parser("status", help="show diary sync counts").set_defaults(func=_status)
    backfill = lsub.add_parser("backfill-ids", help="fill missing Letterboxd entry ids from the Letterboxd diary")
    backfill.add_argument("--dry-run", action="store_true", help="report matches without writing them")
    backfill.set_defaults(func=_backfill_ids)


@contextmanager
def _connect(config: Config) -> Iterator[sqlite3.Connection]:
    conn = db.connect(config.db_path, config.turso)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def _sync(config: Config, args: argparse.Namespace) -> None:
    sync = LetterboxdSync(lambda: _connect(config), make_letterboxd(config), utcnow)
    report = sync.run(dry_run=args.dry_run)
    print(f"copied {report.synced}, failed {len(report.failed)}")
    for entry_id, error in report.failed:
        print(f"#{entry_id}: {error}")
    if args.dry_run:
        for entry_id in report.planned:
            print(f"#{entry_id}")
    w = report.watchlist
    if w is not None:
        if w.error:
            print(f"watchlist: not synced ({w.error})")
        else:
            print(f"watchlist: added {len(w.added)}, removed {len(w.removed)}, failed {len(w.failed)}")
        for film, error in w.failed:
            print(f"watchlist {film}: {error}")
        for title in w.unsynced:
            print(f"watchlist {title}: not on Letterboxd")
    if report.failed or (w is not None and (w.failed or w.error)):
        sys.exit(1)


def _status(config: Config, args: argparse.Namespace) -> None:
    sync = LetterboxdSync(lambda: _connect(config), make_letterboxd(config), utcnow)
    for state, count in sync.status().items():
        print(f"{state}: {count}")


def _backfill_ids(config: Config, args: argparse.Namespace) -> None:
    sync = LetterboxdSync(lambda: _connect(config), make_letterboxd(config), utcnow)
    report = sync.backfill_entry_ids(dry_run=args.dry_run)
    verb = "would update" if args.dry_run else "updated"
    print(f"{verb} {report.updated}, unmatched {len(report.unmatched)}, ambiguous {len(report.ambiguous)}")
    for entry_id in report.unmatched:
        print(f"#{entry_id}: not found in Letterboxd diary")
    for entry_id in report.ambiguous:
        print(f"#{entry_id}: ambiguous in Letterboxd diary")
