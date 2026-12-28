class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class DbUnreachable(Exception):
    """The shared (Turso) database cannot be reached or rejected our credentials."""


class SandboxNotSynced(Exception):
    """A Letterboxd sync command ran on the Sandbox, which is never synced."""

class SyncDisabled(Exception):
    pass


class RemoteModeDisabled(Exception):
    """A TV-control endpoint was called while the backend runs with roku_mode = "remote"."""
