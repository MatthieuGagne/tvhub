"""`tvhub letterboxd`: copy waiting diary entries to Letterboxd."""

import argparse
import sys

from .. import wiring
from ..config import Config


def register(sub: argparse._SubParsersAction) -> None:
    lb = sub.add_parser("letterboxd", help="Letterboxd sync")
    lsub = lb.add_subparsers(dest="letterboxd_cmd", required=True)
    sync = lsub.add_parser("sync", help="copy new, edited and deleted diary entries to Letterboxd")
    sync.add_argument("--dry-run", action="store_true", help="list the entries that would be created, updated or deleted")
    sync.set_defaults(func=_sync)
    lsub.add_parser("status", help="show diary sync counts").set_defaults(func=_status)
    backfill = lsub.add_parser("backfill-ids", help="fill missing Letterboxd entry ids from the Letterboxd diary")
    backfill.add_argument("--dry-run", action="store_true", help="report matches without writing them")
    backfill.set_defaults(func=_backfill_ids)


def _sync(config: Config, args: argparse.Namespace) -> None:
    sync = wiring.sync(config, sandbox=args.sandbox)
    report = sync.run(dry_run=args.dry_run)
    print(f"copied {report.synced}, updated {report.updated}, deleted {report.deleted}, failed {len(report.failed)}")
    for entry_id, error in report.failed:
        print(f"#{entry_id}: {error}")
    if args.dry_run:
        for entry_id in report.planned:
            print(f"#{entry_id}")
    if report.failed:
        sys.exit(1)


def _status(config: Config, args: argparse.Namespace) -> None:
    sync = wiring.sync(config, sandbox=args.sandbox)
    for state, count in sync.status()["counts"].items():
        print(f"{state}: {count}")


def _backfill_ids(config: Config, args: argparse.Namespace) -> None:
    sync = wiring.sync(config, sandbox=args.sandbox)
    report = sync.backfill_ids(dry_run=args.dry_run)
    verb = "would update" if args.dry_run else "updated"
    print(f"{verb} {report.updated}, unmatched {len(report.unmatched)}, ambiguous {len(report.ambiguous)}")
    for entry_id in report.unmatched:
        print(f"#{entry_id}: not found in Letterboxd diary")
    for entry_id in report.ambiguous:
        print(f"#{entry_id}: ambiguous in Letterboxd diary")
