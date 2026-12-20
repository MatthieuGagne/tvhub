from collections.abc import Callable
from datetime import date
from typing import Literal, TypeVar

from .config import RecommendConfig
from .library import FilmMeta

Slot = Literal["new", "gem", "classic"]
SLOTS: tuple[Slot, ...] = ("new", "gem", "classic")

T = TypeVar("T")


def slot_sizes(cfg: RecommendConfig) -> dict[Slot, int]:
    return {"new": cfg.slot_new, "gem": cfg.slot_gem, "classic": cfg.slot_classic}


def _years_before(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:
        return date(day.year - years, 2, 28)


def classify(meta: FilmMeta, today: date, cfg: RecommendConfig, *, floor: bool = True) -> Slot | None:
    """Slot for a film, or None when it is below its slot's vote floor.

    `floor=False` skips the floors, for films the user picked by hand (Want it, want playlists).
    """
    released: date | None = None
    if meta.release_date:
        try:
            released = date.fromisoformat(meta.release_date)
        except ValueError:
            released = None
    cutoff = _years_before(today, cfg.new_window_years)
    if released is not None and released > cutoff:
        return "new" if not floor or meta.vote_count >= cfg.new_min_votes else None
    if meta.vote_count >= cfg.fame_votes:
        return "classic"
    return "gem" if not floor or meta.vote_count >= cfg.gem_min_votes else None


def fill(
    ranked: dict[Slot, list[T]],
    sizes: dict[Slot, int],
    score: Callable[[T], float],
    available: Callable[[T], bool],
) -> list[T]:
    chosen: list[T] = []
    leftovers: list[T] = []
    for slot in SLOTS:
        taken = 0
        for cand in ranked.get(slot, []):
            if taken < sizes[slot]:
                if available(cand):
                    chosen.append(cand)
                    taken += 1
            else:
                leftovers.append(cand)
    total = sum(sizes.values())
    for cand in sorted(leftovers, key=score, reverse=True):
        if len(chosen) >= total:
            break
        if available(cand):
            chosen.append(cand)
    return chosen
