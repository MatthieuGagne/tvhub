"""`tvhub films`: library maintenance commands."""

import argparse
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from .. import db, seen_session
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
    candidates = fsub.add_parser("seen-candidates", help="list unseen film candidates as JSON")
    candidates.add_argument("--genre", help="TMDB genre name")
    candidates.add_argument("--decade", type=int, help="starting year of the decade (e.g. 1980)")
    candidates.add_argument("--person", help="cast or crew name")
    candidates.add_argument("--limit", type=int, default=50, help="maximum number of candidates")
    candidates.set_defaults(func=_seen_candidates)
    answer = fsub.add_parser("answer", help="record a seen-session answer as JSON")
    answer.add_argument("tmdb_id", type=int)
    answer.add_argument("status")
    answer.add_argument("--rating", type=float, help="0.5 to 5.0 in steps of 0.5")
    answer.add_argument("--review", help="review text for a diary entry")
    answer.add_argument("--liked", action="store_true", help="mark a diary entry as liked")
    answer.set_defaults(func=_answer)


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


def _print_json(value: object) -> None:
    print(json.dumps(value, ensure_ascii=False))


def _check_rating(rating: float | None) -> float | None:
    if rating is None:
        return None
    if not 0.5 <= rating <= 5.0 or abs(rating * 2 - round(rating * 2)) > 1e-9:
        raise ValueError(f"rating must be between 0.5 and 5.0 in steps of 0.5, got {rating}")
    return rating


def _seen_candidates(config: Config, args: argparse.Namespace) -> None:
    now = datetime.now().astimezone()
    with _connect(config)() as conn:
        result = seen_session.candidates(
            conn,
            make_tmdb(config),
            genre=args.genre,
            decade=args.decade,
            person=args.person,
            limit=args.limit,
            now=now,
        )
    _print_json(result)


def _answer(config: Config, args: argparse.Namespace) -> None:
    rating = _check_rating(args.rating)
    now = datetime.now().astimezone()
    with _connect(config)() as conn:
        result = seen_session.answer(
            conn,
            make_tmdb(config),
            args.tmdb_id,
            args.status,
            rating=rating,
            review=args.review,
            liked=args.liked,
            now=now,
        )
    if result["status"] == "want":
        result["playlist"] = seen_session.WANT_PLAYLIST
    _print_json(result)
