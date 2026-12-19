from tvhub.tmdb import TmdbDetails, TmdbError, TmdbMovie, TmdbNotFound


class StubTmdb:
    """In-memory TMDB. Set `fail = True` to make every call raise TmdbError."""

    def __init__(self) -> None:
        self.movies: dict[int, TmdbDetails] = {}
        self.search_results: dict[str, list[TmdbMovie]] = {}
        self.recs: dict[int, list[TmdbMovie]] = {}
        self.top: list[TmdbMovie] = []
        self.by_person: dict[int, list[TmdbMovie]] = {}
        self.fail = False
        self.calls: list[str] = []

    def _check(self, name: str) -> None:
        self.calls.append(name)
        if self.fail:
            raise TmdbError("stub failure")

    def search(self, title: str, year: int | None) -> list[TmdbMovie]:
        self._check("search")
        hits = self.search_results.get(title, [])
        if year is None:
            return hits
        return [m for m in hits if m.year is None or m.year == year]

    def details(self, tmdb_id: int) -> TmdbDetails:
        self._check("details")
        if tmdb_id not in self.movies:
            raise TmdbNotFound(f"no movie {tmdb_id}")
        return self.movies[tmdb_id]

    def recommendations(self, tmdb_id: int) -> list[TmdbMovie]:
        self._check("recommendations")
        return self.recs.get(tmdb_id, [])

    def top_rated(self, page: int) -> list[TmdbMovie]:
        self._check("top_rated")
        return self.top if page == 1 else []

    def discover_with_person(self, person_id: int, min_votes: int) -> list[TmdbMovie]:
        self._check("discover_with_person")
        return [m for m in self.by_person.get(person_id, []) if m.vote_count >= min_votes]
