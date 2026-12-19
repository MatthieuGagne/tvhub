"""`tvhub films`: library maintenance commands."""

import argparse
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from .. import db
from ..backfill import backfill_posters, backfill_tmdb
from ..config import Config
from .common import make_tmdb


def register(sub: argparse._SubParsersAction) -> None:
    films = sub.add_parser("films", help="film library maintenance")
    fsub = films.add_subparsers(dest="films_cmd", required=True)
    backfill = fsub.add_parser("backfill-tmdb", help="match films without a TMDB id against TMDB")
    backfill.add_argument("--apply", action="store_true", help="write the matches to the database")
    backfill.set_defaults(func=_backfill_tmdb)
    posters = fsub.add_parser("backfill-posters", help="set the TMDB poster on every film with a TMDB id")
    posters.set_defaults(func=_backfill_posters)


def _connect(config: Config):
    @contextmanager
    def connect() -> Iterator[sqlite3.Connection]:
        conn = db.connect(config.db_path, config.turso)
        try:
            with conn:
                yield conn
        finally:
            conn.close()
    return connect


def _year(year: int | None) -> str:
    return str(year) if year is not None else "?"


def _backfill_tmdb(config: Config, args: argparse.Namespace) -> None:
    result = backfill_tmdb(_connect(config), make_tmdb(config), apply=args.apply)
    for m in result.matched:
        print(
            f"{m.film_id}  {m.title} ({_year(m.year)}) -> "
            f"{m.tmdb_title} ({_year(m.tmdb_year)}) [{m.tmdb_id}]"
        )
    if result.unmatched:
        print("UNMATCHED")
        for film_id, title, year in result.unmatched:
            print(f"{film_id}  {title} ({_year(year)})")
    if result.conflicts:
        print("CONFLICT")
        for m, other in result.conflicts:
            print(f"{m.film_id}  {m.title} ({_year(m.year)}) -> {m.tmdb_title} [{m.tmdb_id}], already film {other}")
    print(
        f"{len(result.matched)} matched, {len(result.unmatched)} unmatched, "
        f"{len(result.conflicts)} conflicts"
    )
    if not args.apply:
        print("dry run: nothing written; re-run with --apply")


def _backfill_posters(config: Config, args: argparse.Namespace) -> None:
    result = backfill_posters(_connect(config), make_tmdb(config))
    if result.failed:
        print("FAILED")
        for film_id, title, error in result.failed:
            print(f"{film_id}  {title}: {error}")
    print(f"{result.updated} updated, {result.skipped} skipped, {len(result.failed)} failed")
