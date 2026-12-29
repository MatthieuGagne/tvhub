"""One catalogue of domain errors: how HTTP and the CLI present each one.

`status`/`code` are the HTTP response the API sends; a spec with no status is
CLI-only. Every catalogued error is reported by the CLI as a single line.
"""

from dataclasses import dataclass

from .deepseek import DeepSeekError, DeepSeekMissing
from .errors import Conflict, DbUnreachable, NotFound, RemoteModeDisabled, SandboxNotSynced, SyncDisabled
from .justwatch import JustWatchError
from .letterboxd import LbdError, LbdMissing
from .roku import RokuControlDisabled, RokuError, RokuUnreachable
from .tmdb import TmdbError, TmdbNotFound, TmdbUnavailable
from .toutv import TouTvError
from .youtube import YouTubeError


@dataclass(frozen=True)
class ErrorSpec:
    status: int | None = None
    code: str | None = None


CATALOGUE: dict[type[Exception], ErrorSpec] = {
    DbUnreachable: ErrorSpec(503, "db_unreachable"),
    RokuControlDisabled: ErrorSpec(503, "tv_control_disabled"),
    RokuUnreachable: ErrorSpec(503, "tv_unreachable"),
    RokuError: ErrorSpec(502, "tv_unreachable"),
    DeepSeekMissing: ErrorSpec(503, "deepseek_unavailable"),
    DeepSeekError: ErrorSpec(502, "deepseek_error"),
    LbdMissing: ErrorSpec(503, "letterboxd_unavailable"),
    LbdError: ErrorSpec(502, "letterboxd_error"),
    JustWatchError: ErrorSpec(502, "justwatch_error"),
    TmdbNotFound: ErrorSpec(404, "not_found"),
    TmdbUnavailable: ErrorSpec(503, "tmdb_unavailable"),
    TmdbError: ErrorSpec(502, "tmdb_error"),
    TouTvError: ErrorSpec(502, "toutv_error"),
    YouTubeError: ErrorSpec(502, "youtube_error"),
    SyncDisabled: ErrorSpec(409, "sync_disabled"),
    RemoteModeDisabled: ErrorSpec(409, "remote_mode"),
    NotFound: ErrorSpec(404, "not_found"),
    Conflict: ErrorSpec(409, "conflict"),
    ValueError: ErrorSpec(400, "bad_request"),
    SandboxNotSynced: ErrorSpec(),
}
