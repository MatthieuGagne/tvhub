"""`tvhub diary`: list, show, add, edit and delete diary entries (and so reviews)."""

import argparse
from datetime import date

from .. import diary_entry, wiring
from ..config import Config
from ..models import check_rating
from ..schemas import DiaryEntry
from .common import (
    add_film_refs, add_log_options, add_yes, log_request, require_yes,
    resolve_cli_ref, year_str,
)


def register(sub: argparse._SubParsersAction) -> None:
    diary = sub.add_parser("diary", help="diary entries and reviews (default: list)")
    dsub = diary.add_subparsers()
    diary.set_defaults(func=_list)

    dsub.add_parser("list", help="list diary entries, newest first").set_defaults(func=_list)

    show = dsub.add_parser("show", help="every field of one diary entry")
    show.add_argument("id", type=int)
    show.set_defaults(func=_show)

    add = dsub.add_parser("add", help="log a film to the diary")
    add_film_refs(add)
    add_log_options(add)
    add.set_defaults(func=_add)

    edit = dsub.add_parser(
        "edit",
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

    delete = dsub.add_parser("delete", help="delete a diary entry (a synced one is kept as lb_sync_state=deleted)")
    delete.add_argument("id", type=int)
    add_yes(delete)
    delete.set_defaults(func=_delete)


def _line(e: DiaryEntry) -> str:
    rating = f"{e.rating:g}★" if e.rating is not None else "-"
    flags = "".join(f for f, on in (("♥", e.liked), ("↻", e.rewatch)) if on)
    review = f"  “{e.review_text}”" if e.review_text else ""
    tags = f"  [{e.tags}]" if e.tags else ""
    return (f"{e.id:>5}  {e.watched_date}  {e.title} ({year_str(e.year)})  {rating}{flags}"
            f"  {e.lb_sync_state}{tags}{review}")


def _list(config: Config, args: argparse.Namespace) -> None:
    page = wiring.hub(config, sandbox=args.sandbox).diary()
    for e in page.items:
        print(_line(e))
    print(f"{page.total} entries")


def _show(config: Config, args: argparse.Namespace) -> None:
    for key, value in wiring.hub(config, sandbox=args.sandbox).diary_entry(args.id).model_dump().items():
        print(f"{key}: {value}")


def _add(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    result = hub.log_film(resolve_cli_ref(hub, args.ref), log_request(args))
    print(f"diary entry {result.diary_entry_id}: {result.lb_sync_state}")


def _edit(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "diary edit")
    changes: dict[str, object] = {}
    if args.date is not None:
        changes["watched_date"] = args.date
    if args.clear_rating or args.rating is not None:
        changes["rating"] = check_rating(args.rating)
    if args.clear_review or args.review is not None:
        changes["review"] = args.review
    if args.tags is not None:
        changes["tags"] = diary_entry.parse_tags(args.tags)
    if args.liked is not None:
        changes["liked"] = args.liked
    if args.rewatch is not None:
        changes["rewatch"] = args.rewatch
    print(_line(wiring.hub(config, sandbox=args.sandbox).edit_diary(args.id, **changes)))


def _delete(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "diary delete")
    wiring.hub(config, sandbox=args.sandbox).delete_diary(args.id)
    print(f"diary entry {args.id} deleted")
