import logging

import httpx
import pytest

from tvhub.tmdb import Tmdb, TmdbError, TmdbNotFound, TmdbUnavailable, trailer_key


def client(routes: dict[str, dict], seen: list[httpx.Request] | None = None, key: str = "v3key") -> Tmdb:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        body = routes.get(request.url.path)
        return httpx.Response(404, json={}) if body is None else httpx.Response(200, json=body)
    return Tmdb(key, transport=httpx.MockTransport(handle))


def test_search_parses_movies_and_years() -> None:
    tmdb = client({"/3/search/movie": {"results": [
        {"id": 603, "title": "The Matrix", "release_date": "1999-03-30", "vote_average": 8.2, "vote_count": 26000},
        {"id": 1, "title": "No Date", "release_date": ""},
    ]}})
    movies = tmdb.search("The Matrix", 1999)
    assert [(m.tmdb_id, m.title, m.year) for m in movies] == [(603, "The Matrix", 1999), (1, "No Date", None)]
    assert movies[0].vote_count == 26000


def test_v3_key_goes_in_query_v4_token_in_header() -> None:
    seen: list[httpx.Request] = []
    client({"/3/movie/top_rated": {"results": []}}, seen, key="short").top_rated(1)
    assert seen[0].url.params["api_key"] == "short"
    token = "x" * 41
    client({"/3/movie/top_rated": {"results": []}}, seen, key=token).top_rated(1)
    assert seen[1].headers["authorization"] == f"Bearer {token}"
    assert "api_key" not in seen[1].url.params


def test_details_with_credits() -> None:
    tmdb = client({"/3/movie/78": {
        "id": 78, "title": "Blade Runner", "release_date": "1982-06-25", "runtime": 117,
        "belongs_to_collection": {"id": 422837},
        "credits": {
            "crew": [{"id": 578, "name": "Ridley Scott", "job": "Director"}, {"id": 9, "name": "X", "job": "Writer"}],
            "cast": [{"id": 3, "name": "Harrison Ford"}, {"id": 4, "name": "Rutger Hauer"}],
        },
    }})
    d = tmdb.details(78)
    assert (d.title, d.year, d.runtime, d.director, d.collection_id) == ("Blade Runner", 1982, 117, "Ridley Scott", 422837)
    assert d.poster_url is None
    assert d.directors == ((578, "Ridley Scott"),)
    assert d.cast[:1] == ((3, "Harrison Ford"),)


def video(key: str, language: str, official: bool, kind: str = "Trailer", site: str = "YouTube") -> dict:
    return {"key": key, "iso_639_1": language, "official": official, "type": kind, "site": site}


def test_trailer_prefers_official_english_then_official_french_then_any() -> None:
    fr, en, other = video("fr", "fr", True), video("en", "en", True), video("any", "fr", False)
    assert trailer_key([other, fr, en]) == "en"
    assert trailer_key([other, fr]) == "fr"
    assert trailer_key([other]) == "any"


def test_trailer_ignores_non_youtube_and_non_trailers() -> None:
    assert trailer_key([video("t", "en", True, kind="Teaser"), video("v", "en", True, site="Vimeo")]) is None
    assert trailer_key([]) is None


def test_details_reads_overview_and_trailer_in_one_request() -> None:
    seen: list[httpx.Request] = []
    tmdb = client({"/3/movie/78": {
        "id": 78, "title": "Blade Runner", "overview": "A blade runner must pursue replicants.",
        "videos": {"results": [video("abc", "en", True)]},
    }}, seen)
    d = tmdb.details(78)
    assert (d.overview, d.trailer_key) == ("A blade runner must pursue replicants.", "abc")
    assert seen[0].url.params["append_to_response"] == "credits,videos,keywords"
    assert seen[0].url.params["include_video_language"] == "en,fr"


def test_details_without_overview_or_videos() -> None:
    d = client({"/3/movie/78": {"id": 78, "title": "Blade Runner", "overview": ""}}).details(78)
    assert (d.overview, d.trailer_key) == (None, None)


def test_details_builds_poster_url_from_poster_path() -> None:
    tmdb = client({"/3/movie/78": {"id": 78, "title": "Blade Runner", "poster_path": "/63N9uy8nd9j7Eog2axPQ8lbr3Wj.jpg"}})
    assert tmdb.details(78).poster_url == "https://image.tmdb.org/t/p/w342/63N9uy8nd9j7Eog2axPQ8lbr3Wj.jpg"


def test_no_key_is_unavailable() -> None:
    with pytest.raises(TmdbUnavailable):
        Tmdb(None).search("x", None)


def test_http_errors_become_tmdb_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(500, json={}))
    with pytest.raises(TmdbError):
        Tmdb("v3key", transport=transport).details(1)


def test_http_404_becomes_tmdb_not_found() -> None:
    with pytest.raises(TmdbNotFound):
        client({}).details(1)


def test_non_json_response_becomes_tmdb_error() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"<html>"))
    with pytest.raises(TmdbError, match="invalid JSON"):
        Tmdb("v3key", transport=transport).details(1)


def test_api_key_is_redacted_from_httpx_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="httpx")
    tmdb = client({"/3/movie/top_rated": {"results": []}}, key="shortkey")
    tmdb.top_rated(1)
    assert "shortkey" not in caplog.text
    assert "api_key=***" in caplog.text


def test_discover_builds_the_expected_query_string() -> None:
    seen: list[httpx.Request] = []
    tmdb = client({"/3/discover/movie": {"results": [
        {"id": 7, "title": "The Shining", "release_date": "1980-05-23"},
    ]}}, seen)
    movies = tmdb.discover(genre_id=27, year_from=1980, year_to=1989, person_id=42, min_votes=500, page=2)
    assert [(m.tmdb_id, m.title, m.year) for m in movies] == [(7, "The Shining", 1980)]
    params = seen[0].url.params
    assert seen[0].url.path == "/3/discover/movie"
    assert params["sort_by"] == "vote_count.desc"
    assert params["with_genres"] == "27"
    assert params["with_people"] == "42"
    assert params["vote_count.gte"] == "500"
    assert params["page"] == "2"
    assert params["primary_release_date.gte"] == "1980-01-01"
    assert params["primary_release_date.lte"] == "1989-12-31"


def test_discover_omits_unset_filters() -> None:
    seen: list[httpx.Request] = []
    client({"/3/discover/movie": {"results": []}}, seen).discover()
    params = seen[0].url.params
    assert params["vote_count.gte"] == "1000"
    assert params["page"] == "1"
    assert "with_genres" not in params
    assert "with_people" not in params
    assert "primary_release_date.gte" not in params
    assert "primary_release_date.lte" not in params


def test_genres_map_lowercase_names_to_tmdb_ids() -> None:
    from tvhub.tmdb import GENRES
    assert GENRES["horror"] == 27
    assert GENRES["science fiction"] == 878
    assert all(name == name.lower() for name in GENRES)


def test_search_person_returns_first_id_or_none() -> None:
    seen: list[httpx.Request] = []
    tmdb = client({"/3/search/person": {"results": [{"id": 5602, "name": "David Lynch"}]}}, seen)
    assert tmdb.search_person("David Lynch") == 5602
    assert seen[0].url.params["query"] == "David Lynch"
    assert client({"/3/search/person": {"results": []}}).search_person("Nobody") is None


def test_details_parses_genres() -> None:
    d = client({"/3/movie/78": {
        "id": 78, "title": "Blade Runner", "genres": [{"id": 878, "name": "Science Fiction"}, {"id": 18, "name": "Drama"}],
    }}).details(78)
    assert d.genres == ("Science Fiction", "Drama")


def test_details_parses_keywords_and_votes() -> None:
    seen: list[httpx.Request] = []
    d = client({"/3/movie/78": {
        "id": 78, "title": "Heat",
        "keywords": {"keywords": [{"id": 9, "name": "heist"}]},
        "vote_average": 7.9, "vote_count": 1234, "release_date": "1995-12-15",
    }}, seen).details(78)
    assert d.keywords == ((9, "heist"),)
    assert (d.vote_average, d.vote_count, d.release_date) == (7.9, 1234, "1995-12-15")
    assert seen[0].url.params["append_to_response"] == "credits,videos,keywords"


def test_discover_mood_ors_genres_and_keywords() -> None:
    seen: list[httpx.Request] = []
    client({"/3/discover/movie": {"results": []}}, seen).discover_mood(
        genre_ids=(53, 80, 18), keyword_ids=(1, 2),
    )
    params = seen[0].url.params
    assert params["with_genres"] == "53|80|18"
    assert params["with_keywords"] == "1|2"


def test_discover_with_keyword_builds_the_expected_query_string() -> None:
    seen: list[httpx.Request] = []
    tmdb = client({"/3/discover/movie": {"results": [
        {"id": 7, "title": "The Shining", "release_date": "1980-05-23", "vote_count": 5000},
    ]}}, seen)
    movies = tmdb.discover_with_keyword(1234, min_votes=500, released_after="1980-01-01")
    assert [(m.tmdb_id, m.release_date) for m in movies] == [(7, "1980-05-23")]
    params = seen[0].url.params
    assert params["with_keywords"] == "1234"
    assert params["sort_by"] == "popularity.desc"
    assert params["vote_count.gte"] == "500"
    assert params["primary_release_date.gte"] == "1980-01-01"


def test_discover_with_keyword_omits_unset_release_date() -> None:
    seen: list[httpx.Request] = []
    client({"/3/discover/movie": {"results": []}}, seen).discover_with_keyword(1234, min_votes=500)
    assert "primary_release_date.gte" not in seen[0].url.params


def test_discover_with_person_sorts_by_popularity() -> None:
    seen: list[httpx.Request] = []
    client({"/3/discover/movie": {"results": []}}, seen).discover_with_person(42, 500)
    assert seen[0].url.params["sort_by"] == "popularity.desc"
    assert seen[0].url.params["page"] == "1"


def test_discover_with_person_and_keyword_pass_page() -> None:
    seen: list[httpx.Request] = []
    client({"/3/discover/movie": {"results": []}}, seen).discover_with_person(42, 500, page=3)
    client({"/3/discover/movie": {"results": []}}, seen).discover_with_keyword(1234, min_votes=500, page=2)
    assert seen[0].url.params["page"] == "3"
    assert seen[1].url.params["page"] == "2"


def test_details_builds_backdrop_url_from_backdrop_path() -> None:
    tmdb = client({"/3/movie/78": {"id": 78, "title": "Blade Runner", "backdrop_path": "/bg78.jpg"}})
    assert tmdb.details(78).backdrop_url == "https://image.tmdb.org/t/p/w780/bg78.jpg"


def test_details_without_backdrop_path() -> None:
    tmdb = client({"/3/movie/78": {"id": 78, "title": "Blade Runner"}})
    assert tmdb.details(78).backdrop_url is None


def test_search_keyword_returns_first_id():
    tmdb = Tmdb(api_key="k")
    seen = {}
    def fake_get(path, **params):
        seen["path"] = path
        return {"results": [{"id": 27, "name": "horror"}]}
    tmdb._get = fake_get
    assert tmdb.search_keyword("horror") == 27
    assert seen["path"] == "/search/keyword"
