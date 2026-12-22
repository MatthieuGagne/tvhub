from datetime import date

import pytest

from tvhub.config import RecommendConfig
from tvhub.library import FilmMeta
from tvhub.slots import SLOTS, classify, fill, slot_sizes

TODAY = date(2026, 12, 20)
CFG = RecommendConfig()


def meta(release, avg, votes):
    return FilmMeta(1, (), (), (), (), release, avg, votes)


def test_slot_constants_and_sizes():
    assert SLOTS == ("new", "gem", "classic")
    assert slot_sizes(CFG) == {"new": 3, "gem": 5, "classic": 2}
    assert CFG.slot_new + CFG.slot_gem + CFG.slot_classic == 10


@pytest.mark.parametrize(
    "release,avg,votes,expected",
    [
        ("2025-01-10", 2.1, 50, "new"),  # rating never matters
        ("2024-12-21", 7.0, 49, None),  # new below vote floor
        ("2024-12-20", 7.0, 4999, "gem"),  # exactly 2 years old → not new
        ("1999-05-01", 3.4, 150, "gem"),
        ("1999-05-01", 9.0, 149, None),  # gem below vote floor
        ("1999-05-01", 4.0, 5000, "classic"),
        (None, 8.0, 100000, "classic"),  # unknown date counts as old
        ("not-a-date", 7.0, 150, "gem"),  # malformed date counts as unknown (old)
    ],
)
def test_classify(release, avg, votes, expected):
    assert classify(meta(release, avg, votes), TODAY, CFG) == expected


def test_classify_without_floor_keeps_obscure_films_in_their_slot():
    assert classify(meta("2025-01-10", 7.0, 3), TODAY, CFG, floor=False) == "new"
    assert classify(meta("1999-05-01", 7.0, 0), TODAY, CFG, floor=False) == "gem"
    assert classify(meta("1999-05-01", 7.0, 5000), TODAY, CFG, floor=False) == "classic"


def test_classify_on_leap_day_uses_feb_28_cutoff():
    today = date(2028, 2, 29)
    assert classify(meta("2026-03-01", 7.0, 50), today, CFG) == "new"
    assert classify(meta("2026-02-28", 7.0, 200), today, CFG) == "gem"


def test_fill_takes_best_available_then_backfills_short_slot():
    ranked = {"new": ["n1"], "gem": ["g1", "g2", "g3"], "classic": []}
    scores = {"n1": 90, "g1": 80, "g2": 70, "g3": 60}
    out = fill(ranked, {"new": 2, "gem": 1, "classic": 1}, scores.get, lambda c: c != "g1")
    assert out == ["n1", "g2", "g3"]
