"""Letterboxd access through the `lbd` CLI (subprocess only)."""

import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .models import LogRequest

Runner = Callable[[list[str]], str]
LBD_TIMEOUT_S = 60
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


_ENTRY_HELPER = str(Path(__file__).with_name("lbd_entry.py"))


def _lbd_python(configured: str | None) -> str:
    """Python of lbd's pipx environment: `lbd_python` from config, else asked of pipx."""
    if configured:
        return configured
    try:
        venvs = subprocess_runner("pipx")(["environment", "--value", "PIPX_LOCAL_VENVS"]).strip()
    except LbdError as e:
        raise LbdMissing("entry", f"cannot find lbd's Python (set lbd_python in config.toml): {e}") from e
    scripts = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return str(Path(venvs) / "letterboxd-cli" / scripts)


def entry_runner(configured_python: str | None) -> Runner:
    """Runs lbd_entry.py with lbd's Python; the Python is looked up on first use only."""
    run: Runner | None = None

    def call(args: list[str]) -> str:
        nonlocal run
        if run is None:
            run = subprocess_runner(_lbd_python(configured_python))
        return run([_ENTRY_HELPER, *args])

    return call


def _patch_body(req: LogRequest) -> str:
    """Always sends rating and review: Letterboxd keeps an omitted field, and `null` clears it."""
    body: dict[str, Any] = {
        "diaryDetails": {"diaryDate": req.watched_date.isoformat(), "rewatch": req.rewatch},
        "rating": req.rating,
        "review": {"text": req.review, "containsSpoilers": False} if req.review else None,
        "like": req.liked,
        "tags": list(req.tags),
    }
    return json.dumps(body)


class Letterboxd:
    def __init__(self, runner: Runner, entry: Runner | None = None) -> None:
        self._run = runner
        self._entry = entry

    def _json(self, args: list[str], runner: Runner | None = None) -> Any:
        out = (runner or self._run)(args)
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

    def edit_entry(self, lid: str, slug: str, req: LogRequest) -> bool:
        """PATCH diary entry `lid` (its boxd.it code). False when Letterboxd no longer has it."""
        return self._entry_call(["edit", lid, slug, _patch_body(req)])

    def delete_entry(self, lid: str, slug: str) -> bool:
        """DELETE diary entry `lid`. False when it was already gone."""
        return self._entry_call(["delete", lid, slug])

    def _entry_call(self, args: list[str]) -> bool:
        """The helper exits non-zero (LbdError) unless the entry was changed or is gone (404)."""
        if self._entry is None:
            raise LbdMissing(" ".join(args[:2]), "no entry helper configured")
        data = self._json(args, self._entry)
        return not (isinstance(data, dict) and data.get("status") == 404)
