from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie, TmdbNotFound


class StubTmdb:
    """In-memory TMDB. Set `fail = True` to make every call raise TmdbError."""

    def __init__(self) -> None:
        self.movies: dict[int, TmdbDetails] = {}
        self.search_results: dict[str, list[TmdbMovie]] = {}
        self.fr_ca_search_results: dict[str, list[TmdbMovie]] = {}
        self.recs: dict[int, list[TmdbMovie]] = {}
        self.rec_pages: dict[tuple[int, int], list[TmdbMovie]] = {}
        self.rec_calls: list[tuple[int, int]] = []
        self.top: list[TmdbMovie] = []
        self.by_person: dict[int, list[TmdbMovie]] = {}
        self.by_person_pages: dict[tuple[int, int], list[TmdbMovie]] = {}
        self.by_keyword: dict[int, list[TmdbMovie]] = {}
        self.by_keyword_pages: dict[tuple[int, int], list[TmdbMovie]] = {}
        self.keyword_calls: list[dict[str, object]] = []
        self.people: dict[str, int] = {}
        self.discover_results: list[TmdbMovie] = []
        self.discover_calls: list[dict[str, object]] = []
        self.fail = False
        self.fail_titles: set[str] = set()
        self.calls: list[str] = []
        self.french_titles: dict[int, str | None] = {}

    def _check(self, name: str) -> None:
        self.calls.append(name)
        if self.fail:
            raise TmdbError("stub failure")

    def search(self, title: str, year: int | None, language: str | None = None) -> list[TmdbMovie]:
        self._check("search")
        if title in self.fail_titles:
            raise TmdbError(f"search failed for {title}")
        hits = self.fr_ca_search_results.get(title, []) if language == "fr-CA" else self.search_results.get(title, [])
        if year is None:
            return hits
        return [m for m in hits if m.year is None or m.year == year]

    def details(self, tmdb_id: int) -> TmdbDetails:
        self._check("details")
        if tmdb_id not in self.movies:
            raise TmdbNotFound(f"no movie {tmdb_id}")
        return self.movies[tmdb_id]

    def french_title(self, tmdb_id: int) -> str | None:
        self._check("french_title")
        return self.french_titles.get(tmdb_id)

    def recommendations(self, tmdb_id: int, page: int = 1) -> list[TmdbMovie]:
        self._check("recommendations")
        self.rec_calls.append((tmdb_id, page))
        if (tmdb_id, page) in self.rec_pages:
            return self.rec_pages[(tmdb_id, page)]
        return self.recs.get(tmdb_id, []) if page == 1 else []

    def top_rated(self, page: int) -> list[TmdbMovie]:
        self._check("top_rated")
        return self.top if page == 1 else []

    def discover_with_person(self, person_id: int, min_votes: int, page: int = 1) -> list[TmdbMovie]:
        self._check("discover_with_person")
        if (person_id, page) in self.by_person_pages:
            movies = self.by_person_pages[(person_id, page)]
        elif page == 1:
            movies = self.by_person.get(person_id, [])
        else:
            movies = []
        return [m for m in movies if m.vote_count >= min_votes]

    def discover_with_keyword(
        self, keyword_id: int, *, min_votes: int, released_after: str | None = None, page: int = 1
    ) -> list[TmdbMovie]:
        self._check("discover_with_keyword")
        self.keyword_calls.append({
            "keyword_id": keyword_id, "min_votes": min_votes, "released_after": released_after,
            "page": page,
        })
        if (keyword_id, page) in self.by_keyword_pages:
            movies = self.by_keyword_pages[(keyword_id, page)]
        elif page == 1:
            movies = self.by_keyword.get(keyword_id, [])
        else:
            movies = []
        return [
            m
            for m in movies
            if m.vote_count >= min_votes
            and (released_after is None or (m.release_date is not None and m.release_date >= released_after))
        ]

    def search_person(self, name: str) -> int | None:
        self._check("search_person")
        return self.people.get(name)

    def search_keyword(self, name: str) -> int | None:
        self._check("search_keyword")
        return self.people.get(f"kw:{name}")

    def discover(
        self,
        *,
        genre_id: int | None = None,
        year_from: int | None = None,
        year_to: int | None = None,
        person_id: int | None = None,
        min_votes: int = 1000,
        page: int = 1,
    ) -> list[TmdbMovie]:
        self._check("discover")
        self.discover_calls.append({
            "genre_id": genre_id, "year_from": year_from, "year_to": year_to,
            "person_id": person_id, "min_votes": min_votes, "page": page,
        })
        if page != 1:
            return []
        return [m for m in self.discover_results if m.vote_count >= min_votes]

    def discover_mood(
        self,
        *,
        genre_ids: tuple[int, ...] = (),
        keyword_ids: tuple[int, ...] = (),
        year_from: int | None = None,
        year_to: int | None = None,
        countries: tuple[str, ...] = (),
        runtime_max: int | None = None,
        min_votes: int = 1000,
        sort_by: str = "popularity.desc",
        page: int = 1,
    ) -> list[TmdbMovie]:
        self._check("discover_mood")
        self.discover_calls.append({
            "genre_ids": list(genre_ids), "keyword_ids": list(keyword_ids),
            "year_from": year_from, "year_to": year_to, "countries": list(countries),
            "runtime_max": runtime_max, "sort_by": sort_by, "page": page,
        })
        return self.discover_results
