from datetime import date

from tvhub.library import FilmMeta
from tvhub.sets import is_deep_cut, is_recent, select

TODAY = date(2026, 12, 20)


def meta(tmdb_id, release="1999-01-01", votes=500, genres=(), keywords=(), directors=()):
    return FilmMeta(
        tmdb_id,
        tuple((tmdb_id * 100 + i, d) for i, d in enumerate(directors)),
        (),
        tuple((tmdb_id * 100 + i, k) for i, k in enumerate(keywords)),
        tuple(genres),
        release,
        7.0,
        votes,
    )


def pick(cands, metas, *, k=10, min_deep=3, min_recent=2, lam=0.7):
    return select(
        cands,
        k,
        lambda c: c[1],
        lambda c: metas.get(c[0]),
        today=TODAY,
        deep_cut_votes=2000,
        min_deep_cuts=min_deep,
        recent_years=2,
        min_recent=min_recent,
        mmr_lambda=lam,
    )


def test_deep_cut_and_recent_boundaries():
    assert is_deep_cut(meta(1, votes=1999), 2000)
    assert not is_deep_cut(meta(1, votes=2000), 2000)
    assert is_recent(meta(1, release="2024-12-21"), TODAY, 2)
    assert not is_recent(meta(1, release="2024-12-20"), TODAY, 2)  # exactly 2 years old
    assert not is_recent(None, TODAY, 2)
    assert is_recent(meta(1, release="2026-03-01"), date(2028, 2, 29), 2)


def test_quotas_are_met_over_plain_relevance_order():
    cands = [(i, float(100 - i)) for i in range(15)]
    metas = {}
    for i in range(10):
        metas[i] = meta(i, release="1990-01-01", votes=5000)
    for i in range(10, 13):
        metas[i] = meta(i, release="1990-01-01", votes=500)  # deep cuts, old
    for i in range(13, 15):
        metas[i] = meta(i, release="2025-06-01", votes=5000)  # recent, not deep
    chosen = pick(cands, metas)
    assert len(chosen) == 10
    ids = [c[0] for c in chosen]
    assert sum(is_deep_cut(metas[i], 2000) for i in ids) >= 3
    assert sum(is_recent(metas[i], TODAY, 2) for i in ids) >= 2


def test_mmr_prefers_diverse_film_over_near_duplicate():
    cands = [(0, 100.0), (1, 99.0), (2, 90.0), (3, 80.0)]
    metas = {
        0: meta(0, votes=500, genres=("Action", "Thriller", "Crime")),
        1: meta(1, votes=500, genres=("Action", "Thriller", "Crime")),  # same content as 0
        2: meta(2, votes=500, genres=("Drama", "Romance")),
        3: meta(3, votes=500, genres=("Comedy",)),
    }
    chosen = pick(cands, metas, k=3, min_deep=0, min_recent=0, lam=0.5)
    ids = [c[0] for c in chosen]
    assert ids[0] == 0
    assert ids[1] == 2  # 99.0 near-duplicate of 0 loses to the diverse 90.0
    assert ids[2] == 3


def test_short_pool_still_fills_when_quotas_cannot_be_met():
    cands = [(i, float(100 - i)) for i in range(5)]
    metas = {i: meta(i, release="1990-01-01", votes=5000) for i in range(5)}
    chosen = pick(cands, metas)
    assert len(chosen) == 5


def test_quota_already_met_by_a_both_film_does_not_underflow():
    cands = [(i, float(100 - i)) for i in range(6)]
    metas = {i: meta(i, release="1990-01-01", votes=5000) for i in range(6)}
    # 0 is a deep cut; 1 is a deep recent film; 2 is non-recent; 3 and 4 are recent.
    metas[0] = meta(0, release="1990-01-01", votes=500)
    metas[1] = meta(1, release="2025-06-01", votes=500)
    metas[3] = meta(3, release="2025-06-01", votes=5000)
    metas[4] = meta(4, release="2025-06-01", votes=5000)
    chosen = pick(cands, metas, k=3, min_deep=1, min_recent=2)
    ids = {c[0] for c in chosen}
    assert ids == {0, 1, 3}  # 1 deep cut (also recent) + 2 recent; the more relevant 2 is skipped


def test_one_film_can_satisfy_both_quotas():
    cands = [(i, float(100 - i)) for i in range(12)]
    metas = {}
    for i in range(12):
        metas[i] = meta(i, release="1990-01-01", votes=5000)
    # Only one deep cut and one recent film, both the same film; and a separate recent non-deep film.
    metas[11] = meta(11, release="2025-06-01", votes=500)
    metas[10] = meta(10, release="2025-06-01", votes=5000)
    # k=2 with min_deep=1, min_recent=2: film 11 plus 10 can cover both quotas in 2 picks.
    chosen = pick(cands, metas, k=2, min_deep=1, min_recent=2)
    ids = {c[0] for c in chosen}
    assert ids == {10, 11}
