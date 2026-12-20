"""Letterboxd access through the `lbd` CLI (subprocess only)."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from typing import Any

from .models import LogRequest

Runner = Callable[[list[str]], str]
LBD_TIMEOUT_S = 60
_TMDB_SLUG_RE = re.compile(r'<meta property="og:url" content="https://letterboxd\.com/film/([a-z0-9-]+)/"')
_ITEM_SLUG_RE = re.compile(r'data-item-slug="([a-z0-9-]+)"')


class LbdError(Exception):
    def __init__(self, command: str, detail: str) -> None:
        super().__init__(f"lbd {command}: {detail}")
        self.command = command
        self.detail = detail


class LbdMissing(LbdError):
    pass


class LbdNotFound(LbdError):
    pass


def film_url(slug: str) -> str:
    return f"https://letterboxd.com/film/{slug}/"


def parse_watchlist_html(page: str) -> list[str]:
    return list(dict.fromkeys(_ITEM_SLUG_RE.findall(page)))


def subprocess_runner(exe: str = "lbd") -> Runner:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}

    def run(args: list[str]) -> str:
        command = " ".join(args)
        try:
            proc = subprocess.run(
                [exe, *args],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=LBD_TIMEOUT_S,
            )
        except FileNotFoundError as e:
            raise LbdMissing(command, f"{exe!r} not found on PATH") from e
        except subprocess.TimeoutExpired as e:
            raise LbdError(command, f"timed out after {LBD_TIMEOUT_S}s") from e
        if proc.returncode != 0:
            raise LbdError(command, (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}")
        return proc.stdout

    return run


class Letterboxd:
    def __init__(self, runner: Runner) -> None:
        self._run = runner

    def _json(self, args: list[str]) -> Any:
        out = self._run(args)
        try:
            return json.loads(out)
        except json.JSONDecodeError as e:
            raise LbdError(" ".join(args), f"invalid JSON output: {e}") from e

    def slug_for_tmdb(self, tmdb_id: int) -> str:
        args = ["web", "get", f"/tmdb/{tmdb_id}/", "--format", "raw"]
        page = self._run(args)
        match = _TMDB_SLUG_RE.search(page)
        if match is None:
            raise LbdNotFound(" ".join(args), f"Letterboxd has no film for TMDB id {tmdb_id}")
        return match.group(1)

    def username(self) -> str:
        args = ["whoami", "--format", "json"]
        data = self._json(args)
        username = data.get("username") if isinstance(data, dict) else None
        if not username:
            raise LbdError(" ".join(args), "not signed in to Letterboxd")
        return str(username)

    def web_get(self, path: str) -> str:
        return self._run(["web", "get", path, "--format", "raw"])

    def watchlist(self, username: str) -> list[str]:
        slugs: list[str] = []
        page = 1
        while True:
            found = parse_watchlist_html(self.web_get(f"/{username}/watchlist/page/{page}/"))
            if not found:
                return slugs
            slugs.extend(found)
            page += 1

    def watchlist_add(self, slug: str) -> None:
        self._run(["web", "watchlist", "add", film_url(slug)])

    def watchlist_remove(self, slug: str) -> None:
        self._run(["web", "watchlist", "remove", film_url(slug)])

    def log(self, slug: str, req: LogRequest, *, dry_run: bool = False) -> str:
        args = ["log", film_url(slug), "--date", req.watched_date.isoformat()]
        if req.rating is not None:
            args += ["--rating", f"{req.rating:g}"]
        if req.review:
            args += ["--review", req.review]
        if req.tags:
            args += ["--tags", ",".join(req.tags)]
        if req.rewatch:
            args.append("--rewatch")
        if req.liked:
            args.append("--like")
        if dry_run:
            args.append("--dry-run")
        return self._run(args)
