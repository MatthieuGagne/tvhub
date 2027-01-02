"""One catalogue of domain errors: how HTTP and the CLI present each one.

`status`/`code` are the HTTP response the API sends; a spec with no status is
CLI-only. Every catalogued error is reported by the CLI as a single line.
"""

from pydantic import ValidationError

from .db import MigrationError
from .deepseek import DeepSeekError, DeepSeekMissing
from .errors import Conflict, DbUnreachable, NotFound, RemoteModeDisabled, SandboxNotSynced, SyncDisabled
from .justwatch import JustWatchError
from .letterboxd import LbdError, LbdMissing
from .roku import RokuControlDisabled, RokuError, RokuUnreachable
from .tmdb import TmdbError, TmdbNotFound, TmdbUnavailable
from .toutv import TouTvError
from .youtube import YouTubeError


# (status, code) for the HTTP API; None for CLI-only errors.
CATALOGUE: dict[type[Exception], tuple[int, str] | None] = {
    DbUnreachable: (503, "db_unreachable"),
    RokuControlDisabled: (503, "tv_control_disabled"),
    RokuUnreachable: (503, "tv_unreachable"),
    RokuError: (502, "tv_unreachable"),
    DeepSeekMissing: (503, "deepseek_unavailable"),
    DeepSeekError: (502, "deepseek_error"),
    LbdMissing: (503, "letterboxd_unavailable"),
    LbdError: (502, "letterboxd_error"),
    JustWatchError: (502, "justwatch_error"),
    TmdbNotFound: (404, "not_found"),
    TmdbUnavailable: (503, "tmdb_unavailable"),
    TmdbError: (502, "tmdb_error"),
    TouTvError: (502, "toutv_error"),
    YouTubeError: (502, "youtube_error"),
    SyncDisabled: (409, "sync_disabled"),
    RemoteModeDisabled: (409, "remote_mode"),
    NotFound: (404, "not_found"),
    Conflict: (409, "conflict"),
    ValueError: (400, "bad_request"),
    # A pydantic ValidationError while building an answer is a server bug, not a client error.
    ValidationError: (500, "server_error"),
    SandboxNotSynced: None,
    MigrationError: None,
}
