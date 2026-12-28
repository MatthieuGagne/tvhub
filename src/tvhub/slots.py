from datetime import date
from typing import Literal

from .config import RecommendConfig
from .library import FilmMeta

Slot = Literal["new", "gem", "classic"]
SLOTS: tuple[Slot, ...] = ("new", "gem", "classic")


def slot_sizes(cfg: RecommendConfig) -> dict[Slot, int]:
    return {"new": cfg.slot_new, "gem": cfg.slot_gem, "classic": cfg.slot_classic}


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return date(day.year - years, 2, 28)


def _release_date(meta: FilmMeta) -> date | None:
    if not meta.release_date:
        return None
    try:
        return date.fromisoformat(meta.release_date)
    except ValueError:
        return None


def classify(meta: FilmMeta, today: date, cfg: RecommendConfig, *, floor: bool = True) -> Slot | None:
    """Slot for a film, or None when it is below its slot's vote floor.

    `floor=False` skips the floors, for films the user picked by hand (Want it, want playlists).
    """
    released = _release_date(meta)
    cutoff = _years_before(today, cfg.new_window_years)
    if released is not None and released > cutoff:
        return "new" if not floor or meta.vote_count >= cfg.new_min_votes else None
    if meta.vote_count >= cfg.fame_votes:
        return "classic"
    return "gem" if not floor or meta.vote_count >= cfg.gem_min_votes else None
