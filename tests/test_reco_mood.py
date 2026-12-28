import pytest

from stub_tmdb import StubTmdb
from tvhub.reco.mood import MoodParseError, MoodQuery, parse_query
from tvhub.tmdb import TmdbMovie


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
    tmdb.search_results["Land of the Dead"] = [TmdbMovie(123, "Land of the Dead", 2005)]
    tmdb.people["kw:zombie"] = 99
    return tmdb


def test_parse_query_horror_example():
    llm = FakeLLM({
        "anchors": ["Land of the Dead"],
        "genres": ["Horror"],
        "keywords": ["zombie"],
        "era": None,
        "vibe": "gory zombie survival",
    })
    q = parse_query(llm, "horror like Land of the Dead", tmdb_with())
    assert q.anchors == ("Land of the Dead",)
    assert q.anchor_ids == (123,)
    assert q.genres == ("horror",)
    assert q.keywords == ((99, "zombie"),)
    assert q.vibe == "gory zombie survival"
    assert q.era is None


def test_parse_query_classic_example():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": {"from": 1950, "to": 1959}, "popularity": "classic"})
    q = parse_query(llm, "classic 50s movies", StubTmdb())
    assert q.era == (1950, 1959)
    assert q.popularity == "classic"
    assert q.anchor_ids == ()


def test_parse_query_rejects_empty_parse():
    llm = FakeLLM({"anchors": [], "genres": [], "keywords": [], "era": None, "vibe": ""})
    with pytest.raises(MoodParseError):
        parse_query(llm, "something", StubTmdb())


def test_mood_query_round_trips_json():
    q = MoodQuery(anchors=("X",), anchor_ids=(1,), genres=("horror",), keywords=((2, "zombie"),),
                  era=(1950, 1959), runtime_max=120, countries=("US",), popularity="classic", vibe="tense")
    assert MoodQuery.from_json(q.to_json()) == q
