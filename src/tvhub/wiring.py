"""Which database and which providers a command gets: the one place a Config becomes a wired tvhub."""

from pathlib import Path

from .config import Config
from .db import Database


def sandbox_path(db_path: Path) -> Path:
    """The Sandbox file next to the Live database file: data/tvhub.db -> data/tvhub.sandbox.db."""
    return db_path.with_name(f"{db_path.stem}.sandbox{db_path.suffix}")


def database(config: Config, *, sandbox: bool) -> Database:
    if sandbox:
        path = sandbox_path(config.db_path)
        assert path != config.db_path
        return Database(path, None, sandbox=True)
    return Database(config.db_path, config.turso)
