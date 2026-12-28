from tvhub.reco.neighbors import NeighborSet
from tvhub.reco.retrieve import neighbour_candidates, rotate


def test_rotate_covers_every_item_before_repeating():
    items = list(range(10))
    windows = [rotate(items, i, 4) for i in range(3)]       # 4 + 4 + 2 wrap → all 10 seen
    assert set().union(*map(set, windows)) == set(items)
    assert all(len(w) == 4 and len(set(w)) == 4 for w in windows)


def test_rotate_is_deterministic_and_order_independent():
    assert rotate([3, 1, 2, 5], 1, 2) == rotate([5, 2, 1, 3], 1, 2)
    rows = [{"tmdb_id": i} for i in (4, 1, 3)]
    assert rotate(rows, 0, 2, key=lambda r: r["tmdb_id"]) == rotate(rows[::-1], 0, 2, key=lambda r: r["tmdb_id"])


def test_rotate_small_or_empty_input():
    assert sorted(rotate([1, 2], 7, 5)) == [1, 2]
    assert rotate([], 3, 5) == []


def test_consecutive_windows_differ():
    items = list(range(100))
    assert not set(rotate(items, 0, 12)) & set(rotate(items, 1, 12))


def test_neighbour_candidates_merges_crowd_and_content_and_caps_per_seed():
    a = NeighborSet(crowd=[(1, 0.9), (2, 0.8), (3, 0.1)], content=[(2, 0.7)])
    b = NeighborSet(crowd=[], content=[(1, 0.5)])
    got = neighbour_candidates([a, b], per_seed=2)
    assert set(got) == {1, 2}                    # 3 is past the per-seed cap
    assert got[2] > got[1]                       # 2 wins on summed score (0.8+0.7 vs 0.9+0.5); both reached from two sources
