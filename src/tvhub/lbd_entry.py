"""Edit or delete one Letterboxd diary entry through lbd's signed-in web session.

`lbd` has no edit/delete command, so tvhub runs this file with the Python of lbd's own
(pipx) environment and uses its web client. Standalone: it must not import tvhub.

    python lbd_entry.py edit ENTRY_ID FILM_SLUG BODY_JSON
    python lbd_entry.py delete ENTRY_ID FILM_SLUG

Prints {"status": <HTTP status>} for a success or a 404 (entry gone); any other status exits
non-zero. ENTRY_ID is the boxd.it code; the film's page supplies the CSRF token. Never prints
the session.
"""

import json
import sys


def main(argv: list[str]) -> int:
    from letterboxd_cli.cli import build_parser
    from letterboxd_cli.web import LetterboxdWebClient

    arity = {"edit": 4, "delete": 3}
    if not argv or arity.get(argv[0]) != len(argv):
        print(__doc__, file=sys.stderr)
        return 2
    action, entry_id, slug, *rest = argv
    client = LetterboxdWebClient.from_args(build_parser().parse_args(["web", "get", "/"]))
    film = client.get(f"/film/{slug}/json/")
    if film.status != 200:
        print(f"film {slug}: HTTP {film.status}", file=sys.stderr)
        return 1
    headers = {"Accept": "application/json"}
    csrf = str(json.loads(film.text).get("csrf") or "")
    if csrf:
        headers["X-CSRF-TOKEN"] = csrf
    body = None
    if action == "edit":
        body = rest[0].encode("utf-8")
        headers["Content-Type"] = "application/json; charset=UTF-8"
    method = "PATCH" if action == "edit" else "DELETE"
    response = client.request(method, f"/api/v0/production-log-entry/{entry_id}", body=body, headers=headers)
    if response.status != 404 and not 200 <= response.status < 300:
        print(f"{method} entry {entry_id}: HTTP {response.status}", file=sys.stderr)
        return 1
    print(json.dumps({"status": response.status}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
