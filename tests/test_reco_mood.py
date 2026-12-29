import pytest

from fake_embedder import FakeEmbedder
from stub_tmdb import StubTmdb
from tvhub.library import FilmMeta
from tvhub.reco import artifacts as art
from tvhub.reco.mood import (
    MoodParseError,
    MoodQuery,
    blend,
    filters_ok,
    loosen_label,
    loosened_era,
    mood_fit_scores,
    parse_query,
)
from tvhub.tmdb import TmdbMovie


def meta(tmdb_id, genres, year, keywords=((99, "zombie"),), runtime=None, countries=()):
    return FilmMeta(
        tmdb_id, (), (), tuple(keywords), tuple(genres), f"{year}-01-01", 7.0, 500,
        None, runtime, tuple(countries),
    )


class FakeLLM:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def complete_json(self, system, user):
        self.calls.append((system, user))
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


def tmdb_with():
    tmdb = StubTmdb()
    tmdb.people["kw:zombie"] = 99
    return tmdb


def resolver(known: dict[tuple[str, int | None], int]):
    calls: list[tuple[str, int | None]] = []

    def resolve(title: str, year: int | None) -> int | None:
        calls.append((title, year))
        return known.get((title, year))

    resolve.calls = calls  # type: ignore[attr-defined]
    return resolve


def test_parse_query_horror_example():
    llm = FakeLLM({
        "anchors": ["Land of the Dead"],
        "genres": ["Horror"],
        "keywords": ["zombie"],
        "era": None,
        "vibe": "gory zombie survival",
    })
    q = parse_query(llm, "horror like Land of the Dead", tmdb_with(), resolver({("Land of the Dead", None): 123}))
    assert q.anchors == ("Land of the Dead",)
    assert q.anchor_ids == (123,)
    assert q.genres == ("horror",)
    assert q.keywords == ((99, "zombie"),)
    assert q.vibe == "gory zombie survival"
    assert q.era is None


def test_parse_query_classic_example():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": {"from": 1950, "to": 1959}, "popularity": "classic"})
    q = parse_query(llm, "classic 50s movies", StubTmdb(), resolver({}))
    assert q.era == (1950, 1959)
    assert q.popularity == "classic"
    assert q.anchor_ids == ()


def test_parse_query_rejects_empty_parse():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": None, "vibe": ""})
    with pytest.raises(MoodParseError):
        parse_query(llm, "something", StubTmdb(), resolver({}))


def test_parse_query_passes_anchor_years_and_drops_unmatched_anchors():
    llm = FakeLLM({
        "anchors": [{"title": "The Thing", "year": 1982}, "Nowhere Film", {"title": "Alien"}],
        "genres": ["Horror"], "keywords": [], "era": None, "vibe": None,
    })
    resolve = resolver({("The Thing", 1982): 1091, ("Alien", None): 348})
    q = parse_query(llm, "like The Thing (1982), Alien", StubTmdb(), resolve)
    assert resolve.calls == [("The Thing", 1982), ("Nowhere Film", None), ("Alien", None)]
    assert q.anchors == ("The Thing", "Alien")
    assert q.anchor_ids == (1091, 348)


def test_mood_query_round_trips_json():
    q = MoodQuery(anchors=("X",), anchor_ids=(1,), genres=("horror",), keywords=((2, "zombie"),),
                  era=(1950, 1959), runtime_max=120, countries=("US",), popularity="classic", vibe="tense")
    assert MoodQuery.from_json(q.to_json()) == q


def test_filters_genre_era_keyword_runtime_country():
    q = MoodQuery(genres=("horror",), era=(1950, 1959), keywords=((99, "zombie"),),
                  runtime_max=120, countries=("US",))
    assert filters_ok(meta(1, ["Horror"], 1955, runtime=100, countries=("US",)), q, frozenset())
    assert not filters_ok(meta(2, ["Comedy"], 1955), q, frozenset())
    assert not filters_ok(meta(3, ["Horror"], 1960), q, frozenset())
    assert not filters_ok(meta(4, ["Horror"], 1955, keywords=((1, "other"),)), q, frozenset())
    assert not filters_ok(meta(5, ["Horror"], 1955, runtime=150), q, frozenset())
    assert not filters_ok(meta(6, ["Horror"], 1955, countries=("FR",)), q, frozenset())


def test_filters_match_any_parsed_genre():
    q = MoodQuery(genres=("thriller", "crime", "drama"))
    assert filters_ok(meta(1, ["Thriller", "Crime"], 1975), q, frozenset())
    assert not filters_ok(meta(2, ["Comedy"], 1975), q, frozenset())


def test_loosening_order_and_labels():
    q = MoodQuery(era=(1950, 1959), keywords=((99, "zombie"),), vibe="tense")
    assert loosen_label(q, "vibe") == "vibe dropped"
    assert loosen_label(q, "keywords") == "keywords relaxed"
    assert loosen_label(q, "era") == "era widened to 1945–64"
    assert loosened_era(q) == (1945, 1964)
    loose = frozenset({"vibe", "keywords"})
    assert filters_ok(meta(1, [], 1955, keywords=()), q, loose)
    assert not filters_ok(meta(1, [], 1944, keywords=()), q, frozenset({"vibe", "keywords", "era"}))


def test_blend_and_mood_fit():
    assert blend(80.0, 40.0) == 68.0
    q = MoodQuery(anchors=("Anchor",), anchor_ids=(1,), vibe="tense")
    metas = {10: meta(10, ["Horror"], 2000)}
    scores, new_vectors = mood_fit_scores(metas, q, FakeEmbedder(), {})
    assert 0.0 <= scores[10] <= 100.0
    assert set(new_vectors) == {10}


def test_mood_fit_empty_returns_zero_and_no_vectors():
    metas = {10: meta(10, ["Horror"], 2000)}
    scores, new_vectors = mood_fit_scores(metas, MoodQuery(), FakeEmbedder(), {})
    assert scores == {10: 0.0}
    assert new_vectors == {}
    scores, new_vectors = mood_fit_scores({}, MoodQuery(anchors=("Anchor",)), FakeEmbedder(), {})
    assert scores == {} and new_vectors == {}


def test_mood_fit_stored_vectors_match_fresh_embedding():
    q = MoodQuery(anchors=("zombie horror",), anchor_ids=(1,), vibe="tense gory")
    metas = {
        10: meta(10, ["Horror"], 2000, keywords=((99, "zombie"),)),
        11: meta(11, ["Comedy"], 1999, keywords=((1, "zombie"),)),
        12: meta(12, ["Drama"], 2010, keywords=((99, "zombie"),)),
    }
    fresh_scores, vectors = mood_fit_scores(metas, q, FakeEmbedder(), {})
    stored = {
        tmdb_id: art.unpack_vector(art.pack_vector(vector))
        for tmdb_id, vector in vectors.items()
    }
    stored_scores, new_vectors = mood_fit_scores(metas, q, FakeEmbedder(), stored)
    assert new_vectors == {}
    for tmdb_id in metas:
        assert abs(stored_scores[tmdb_id] - fresh_scores[tmdb_id]) <= 0.2


def test_mood_fit_skips_embedding_stored_films():
    q = MoodQuery(anchors=("Anchor",), anchor_ids=(1,), vibe="tense")
    metas = {
        10: meta(10, ["Horror"], 2000),
        11: meta(11, ["Comedy"], 2001, keywords=((1, "funny"),)),
    }
    _, vectors = mood_fit_scores(metas, q, FakeEmbedder(), {})
    stored = {10: vectors[10]}
    embedder = FakeEmbedder()
    scores, new_vectors = mood_fit_scores(metas, q, embedder, stored)
    assert set(scores) == {10, 11}
    assert set(new_vectors) == {11}
    assert embedder.calls == 1
    assert len(embedder.texts) == 3  # one missing film + anchor + vibe
    assert not any("Horror" in text for text in embedder.texts)
    assert any("Comedy" in text for text in embedder.texts)
