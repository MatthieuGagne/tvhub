"""`tvhub playlist`: list, show and edit playlists and their films."""

import argparse

from .. import wiring
from ..config import Config
from .common import (
    add_film_refs, add_yes, require_yes, resolve_cli_ref, resolve_playlist, year_str,
)


def register(sub: argparse._SubParsersAction) -> None:
    playlist = sub.add_parser("playlist", help="playlists and their films (default: list)")
    psub = playlist.add_subparsers()
    playlist.set_defaults(func=_list)

    def on_playlist(name: str, help: str) -> argparse.ArgumentParser:
        leaf = psub.add_parser(name, help=help)
        leaf.add_argument("playlist", help="playlist id or name")
        return leaf

    psub.add_parser("list", help="list playlists").set_defaults(func=_list)

    on_playlist("show", "the films of a playlist, in order").set_defaults(func=_show)

    add = on_playlist("add", "append films to a playlist")
    add_film_refs(add, many=True)
    add.add_argument("--note")
    add.set_defaults(func=_add)

    remove = on_playlist("remove", "take films out of a playlist")
    add_film_refs(remove, many=True)
    add_yes(remove)
    remove.set_defaults(func=_remove)

    create = psub.add_parser("create", help="create a local playlist")
    create.add_argument("name")
    create.add_argument("--description")
    create.add_argument("--remove-when-watched", action="store_true", help="drop films once they are watched")
    create.set_defaults(func=_create)

    rename = psub.add_parser("rename", help="rename a playlist")
    rename.add_argument("id", type=int)
    rename.add_argument("name")
    rename.set_defaults(func=_rename)

    delete = psub.add_parser("delete", help="delete a playlist and its entries")
    delete.add_argument("id", type=int)
    add_yes(delete)
    delete.set_defaults(func=_delete)

    move = on_playlist("move", "move a film to a position (0 = first)")
    add_film_refs(move)
    move.add_argument("--position", type=int, required=True)
    move.set_defaults(func=_move)

    note = on_playlist("note", "set or clear the note on a film in a playlist")
    add_film_refs(note)
    text = note.add_mutually_exclusive_group(required=True)
    text.add_argument("--note")
    text.add_argument("--clear", action="store_true")
    note.set_defaults(func=_note)


def _list(config: Config, args: argparse.Namespace) -> None:
    for p in wiring.hub(config, sandbox=args.sandbox).playlists():
        flag = "  (remove when watched)" if p["remove_when_watched"] else ""
        print(f"{p['id']:>4}  {p['name']}  {p['film_count']} films  {p['source']}{flag}")


def _show(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    page = hub.playlist(resolve_playlist(hub, args.playlist))
    print(page["playlist"]["name"])
    for f in page["items"]:
        note = f"  — {f['note']}" if f["note"] else ""
        print(f"{f['position']:>4}  {f['title']} ({year_str(f['year'])})  [film {f['id']}]{note}")


def _add(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    playlist_id = resolve_playlist(hub, args.playlist)
    for ref in args.refs:
        film_id = resolve_cli_ref(hub, ref)
        added = hub.add_to_playlist(playlist_id, film_id, args.note)["added"]
        print(f"film {film_id}: {'added' if added else 'already there'}")


def _remove(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "playlist remove")
    hub = wiring.hub(config, sandbox=args.sandbox)
    playlist_id = resolve_playlist(hub, args.playlist)
    for ref in args.refs:
        film_id = resolve_cli_ref(hub, ref)
        hub.remove_from_playlist(playlist_id, film_id)
        print(f"film {film_id}: removed")


def _create(config: Config, args: argparse.Namespace) -> None:
    row = wiring.hub(config, sandbox=args.sandbox).create_playlist(
        args.name, args.description, args.remove_when_watched
    )
    print(f"playlist {row['id']}: {row['name']}")


def _rename(config: Config, args: argparse.Namespace) -> None:
    row = wiring.hub(config, sandbox=args.sandbox).update_playlist(args.id, args.name)
    print(f"playlist {row['id']}: {row['name']}")


def _delete(config: Config, args: argparse.Namespace) -> None:
    require_yes(args, "playlist delete")
    wiring.hub(config, sandbox=args.sandbox).delete_playlist(args.id)
    print(f"playlist {args.id} deleted")


def _move(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    playlist_id = resolve_playlist(hub, args.playlist)
    film_id = resolve_cli_ref(hub, args.ref)
    hub.move_playlist_entry(playlist_id, film_id, args.position)
    print(f"film {film_id}: moved")


def _note(config: Config, args: argparse.Namespace) -> None:
    hub = wiring.hub(config, sandbox=args.sandbox)
    playlist_id = resolve_playlist(hub, args.playlist)
    film_id = resolve_cli_ref(hub, args.ref)
    hub.set_playlist_note(playlist_id, film_id, None if args.clear else args.note)
    print(f"film {film_id}: note {'cleared' if args.clear else 'set'}")
