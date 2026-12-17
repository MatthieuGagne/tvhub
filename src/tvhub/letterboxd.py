"""Letterboxd access through the `lbd` CLI (subprocess only)."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from typing import Any

from .models import FilmInfo, LogRequest

Runner = Callable[[list[str]], str]
LBD_TIMEOUT_S = 60
_URL_SLUG_RE = re.compile(r"letterboxd\.com/film/([a-z0-9-]+)", re.IGNORECASE)
_BARE_SLUG_RE = re.compile(r"^[a-z0-9-]+$")
_TMDB_RE = re.compile(r'data-tmdb-id="(\d+)"')
_TMDB_SLUG_RE = re.compile(r'<meta property="og:url" content="https://letterboxd\.com/film/([a-z0-9-]+)/"')


class LbdError(Exception):
    def __init__(self, command: str, detail: str) -> None:
        super().__init__(f"lbd {command}: {detail}")
        self.command = command
        self.detail = detail


class LbdMissing(LbdError):
    pass


class LbdNotFound(LbdError):
    pass


def slug_from_ref(ref: str) -> str:
    ref = ref.strip()
    if m := _URL_SLUG_RE.search(ref):
        return m.group(1).lower()
    if _BARE_SLUG_RE.match(ref):
        return ref
    raise ValueError(f"not a Letterboxd film URL or slug: {ref!r}")


def film_url(slug: str) -> str:
    return f"https://letterboxd.com/film/{slug}/"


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

    def film(self, slug: str) -> FilmInfo:
        args = ["film", slug, "--format", "json"]
        data = self._json(args)
        try:
            if not data.get("uid"):
                # lbd answers a non-existent slug with placeholder data instead of failing.
                raise LbdNotFound(" ".join(args), f"Letterboxd has no film {slug!r}")
            raw = data.get("raw_json") or {}
            directors = data.get("directors") or []
            info_slug = data["slug"]
            title = data["name"]
        except (KeyError, TypeError, AttributeError) as e:
            raise LbdError(" ".join(args), f"unexpected output, missing {e}") from e
        page = self._run(["web", "get", f"/film/{info_slug}/", "--format", "raw"])
        tmdb = _TMDB_RE.search(page)
        return FilmInfo(
            slug=info_slug,
            title=title,
            year=data.get("year"),
            poster_url=(data.get("poster_urls") or {}).get("image230"),
            runtime=raw.get("runTime"),
            director=", ".join(directors) or None,
            tmdb_id=int(tmdb.group(1)) if tmdb else None,
        )

    def recs(self, *, pages: int = 6, limit: int = 300) -> list[dict[str, Any]]:
        args = [
            "recs", "--pages", str(pages), "--pool-size", "500",
            "--limit", str(limit), "--format", "json",
        ]
        data = self._json(args)
        if not isinstance(data, list):
            raise LbdError(" ".join(args), "expected a JSON list")
        return data

    def cache_rows(self, kind: str, limit: int = 1000) -> list[dict[str, Any]]:
        args = ["query", "--source", "local", "--kind", kind, "--format", "json", "--limit", str(limit)]
        data = self._json(args)
        if not isinstance(data, list):
            raise LbdError(" ".join(args), "expected a JSON list")
        return data

    def slug_for_tmdb(self, tmdb_id: int) -> str:
        args = ["web", "get", f"/tmdb/{tmdb_id}/", "--format", "raw"]
        page = self._run(args)
        match = _TMDB_SLUG_RE.search(page)
        if match is None:
            raise LbdNotFound(" ".join(args), f"Letterboxd has no film for TMDB id {tmdb_id}")
        return match.group(1)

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
