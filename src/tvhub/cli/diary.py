"""`tvhub diary`: list, show, add, edit and delete diary entries (and so reviews)."""

import argparse
from datetime import date

from ..config import Config
from ..models import LogRequest
from .common import (
    add_db_group, add_db_leaf, add_yes, check_rating, make_target_hub, require_yes, resolve_cli_ref,
)


def register(sub: argparse._SubParsersAction) -> None:
    diary = sub.add_parser("diary", help="diary entries and reviews (default: list)")
    dsub = add_db_group(diary)
    diary.set_defaults(func=_list)

    add_db_leaf(dsub, "list", help="list diary entries, newest first").set_defaults(func=_list)

    show = add_db_leaf(dsub, "show", help="every field of one diary entry")
    show.add_argument("id", type=int)
    show.set_defaults(func=_show)

    add = add_db_leaf(dsub, "add", help="log a film to the diary")
    add.add_argument("ref", help="film id, tmdb:<id> or title")
    add.add_argument("--date", type=date.fromisoformat, default=date.today(), help="watched date (default: today)")
    add.add_argument("--rating", type=float, help="0.5 to 5.0 in steps of 0.5")
    add.add_argument("--review")
    add.add_argument("--tags", default="", help="comma-separated")
    add.add_argument("--like", action="store_true")
    add.add_argument("--rewatch", action="store_true")
    add.set_defaults(func=_add)

    edit = add_db_leaf(
        dsub, "edit",
        help="change fields of a diary entry; a review is the entry's --review",
        description="Change only the fields given. Reviews live on the diary entry: set one with --review, "
        "remove it with --clear-review. A synced entry becomes dirty so the edit reaches Letterboxd.",
    )
    edit.add_argument("id", type=int)
    edit.add_argument("--date", type=date.fromisoformat)
    rating = edit.add_mutually_exclusive_group()
    rating.add_argument("--rating", type=float, help="0.5 to 5.0 in steps of 0.5")
    rating.add_argument("--clear-rating", action="store_true")
    review = edit.add_mutually_exclusive_group()
    review.add_argument("--review", help="replace the review text")
    review.add_argument("--clear-review", action="store_true", help="remove the review")
    edit.add_argument("--tags", help='comma-separated, replaces all tags; "" clears them')
    like = edit.add_mutually_exclusive_group()
    like.add_argument("--like", dest="liked", action="store_const", const=True)
    like.add_argument("--unlike", dest="liked", action="store_const", const=False)
    edit.add_argument("--rewatch", action=argparse.BooleanOptionalAction)
    add_yes(edit)
    edit.set_defaults(func=_edit)

    delete = add_db_leaf(dsub, "delete", help="delete a diary entry (a synced one is kept as lb_sync_state=deleted)")
    delete.add_argument("id", type=int)
    add_yes(delete)
    delete.set_defaults(func=_delete)


def _tags(value: str) -> tuple[str, ...]:
    return tuple(t.strip() for t in value.split(",") if t.strip())


def _line(e: dict) -> str:
    rating = f"{e['rating']:g}★" if e["rating"] is not None else "-"
    flags = "".join(f for f, on in (("♥", e["liked"]), ("↻", e["rewatch"])) if on)
    review = f"  “{e['review_text']}”" if e["review_text"] else ""
    tags = f"  [{e['tags']}]" if e["tags"] else ""
    return (f"{e['id']:>5}  {e['watched_date']}  {e['title']} ({e['year'] or '?'})  {rating}{flags}"
            f"  {e['lb_sync_state']}{tags}{review}")


def _list(config: Config, args: argparse.Namespace) -> None:
    page = make_target_hub(config, args).diary()
    for e in page["items"]:
        print(_line(e))
    print(f"{page['total']} entries")


def _show(config: Config, args: argparse.Namespace) -> None:
    for key, value in make_target_hub(config, args).diary_entry(args.id).items():
        print(f"{key}: {value}")


def _add(config: Config, args: argparse.Namespace) -> None:
    hub = make_target_hub(config, args)
    req = LogRequest(
        watched_date=args.date,
        rating=check_rating(args.rating),
        review=args.review,
        liked=args.like,
        rewatch=args.rewatch,
        tags=_tags(args.tags),
    )
    result = hub.log_film(resolve_cli_ref(hub, args.ref), req)
    print(f"diary entry {result['diary_entry_id']}: {result['lb_sync_state']}")


def _edit(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "diary edit")
    hub = make_target_hub(config, args)
    current = hub.diary_entry(args.id)
    req = LogRequest(
        watched_date=args.date or date.fromisoformat(current["watched_date"]),
        rating=None if args.clear_rating else check_rating(args.rating) if args.rating is not None
        else current["rating"],
        review=None if args.clear_review else args.review if args.review is not None else current["review_text"],
        liked=bool(current["liked"]) if args.liked is None else args.liked,
        rewatch=bool(current["rewatch"]) if args.rewatch is None else args.rewatch,
        tags=_tags(current["tags"] or "") if args.tags is None else _tags(args.tags),
    )
    hub.update_diary(args.id, req)
    print(_line(hub.diary_entry(args.id)))


def _delete(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "diary delete")
    make_target_hub(config, args).delete_diary(args.id)
    print(f"diary entry {args.id} deleted")
