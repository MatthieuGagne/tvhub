import json
from dataclasses import asdict
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fake_embedder import FakeEmbedder
from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_tmdb import StubTmdb
from test_recommend import make_details
from tvhub import db, library
from tvhub.api import create_app
from tvhub.justwatch import JustWatchError
from tvhub.letterboxd import Letterboxd
from tvhub.models import LogRequest, SearchHit, StreamOffer
from tvhub.reco import artifacts as art
from tvhub.reco.embed import film_text
from tvhub.reco.neighbors import Neighbors
from tvhub.roku import Roku
from tvhub.tmdb import TmdbMovie

NOW = "2026-12-01T00:00:00+00:00"


TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1")
NETFLIX = StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1")


class FakeJustWatch(StubJustWatch):
    def __init__(self, hits=None, *, fail=()):
        super().__init__()
        self.hits = dict(hits or {})
        self.fail = set(fail)

    def search(self, query: str):
        self.search_calls.append(query)
        if query in self.fail:
            raise JustWatchError(f"JustWatch failed for {query}")
        hit = self.hits.get(query)
        return [hit] if hit else []


def jw_hit(tmdb_id: int, title: str, year: int | None, offers: tuple[StreamOffer, ...] = (TUBI,)):
    return SearchHit(title, year, None, tmdb_id, f"jw-{tmdb_id}"), offers


def make_meta(tmdb_id: int, keyword: int = 1) -> library.FilmMeta:
    return library.FilmMeta(
        tmdb_id, ((1, "Dir"),), ((2, "Actor"),), ((keyword, f"k{keyword}"),), ("Horror",),
        "1990-01-01", 7.0, 500,
    )


def make_client(tmp_path: Path, *, justwatch=None):
    tmdb = StubTmdb()
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db",
        ["tubi"],
        letterboxd=Letterboxd(lambda args: ""),
        justwatch=justwatch or StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport),
        now=lambda: NOW,
        sleep=lambda s: None,
        tmdb=tmdb,
    )
    hub.startup()
    return TestClient(create_app(hub)), hub, tmdb


def add_film(conn, tmdb_id: int, *, rating: float | None = None, justwatch_id: str | None = None) -> int:
    film_id = library.find_or_create_film(
        conn, title=f"Film {tmdb_id}", year=2000, tmdb_id=tmdb_id,
        poster_url=f"https://img/{tmdb_id}.jpg", justwatch_id=justwatch_id,
    )
    if rating is not None:
        library.add_diary_entry(
            conn, film_id, LogRequest(watched_date=date(2026, 12, 1), rating=rating), origin="app"
        )
    if justwatch_id is not None:
        offers = [asdict(StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"))]
        library.put_film_offer(conn, justwatch_id, json.dumps(offers), NOW)
    return film_id


def seed_neighbors(conn, source_tmdb: int, crowd=(), content=()) -> None:
    def blob(pairs):
        if not pairs:
            return None
        ids = np.array([i for i, _ in pairs], dtype=np.int32)
        scores = np.array([s for _, s in pairs], dtype=np.float32)
        return art.pack_neighbors(ids, scores)

    version = art.create_version(conn, NOW)
    art.write_neighbors(conn, version, [(source_tmdb, blob(crowd), blob(content))])
    art.activate(conn, version)


def test_unseen_film_returns_scored_neighbours_and_loved_diary_films(tmp_path: Path) -> None:
    client, hub, _ = make_client(tmp_path)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        film_ids = {}
        for tmdb_id in range(201, 216):
            film_ids[tmdb_id] = add_film(
                conn, tmdb_id,
                rating=({201: 3.5, 205: 5.0, 206: 4.5, 207: 4.0}.get(tmdb_id)),
                justwatch_id="jw203" if tmdb_id == 203 else None,
            )
        library.upsert_recommendation_exclusion(conn, library.get_film_by_tmdb(conn, 202)["id"], "dismissed", NOW)
        metas = [make_meta(i, 7 if i in {201, 203, 205, 206, 207} else 8) for i in range(201, 216)]
        library.put_tmdb_meta(conn, metas, NOW)
        crowd = [(201, 0.9), (202, 0.8), (203, 0.7)]
        content = [(205, 0.95), (206, 0.6), (207, 0.5), *((i, 0.4) for i in range(208, 216))]
        seed_neighbors(conn, 500, crowd=crowd, content=content)

    body = client.get(f"/api/films/{source}/similar").json()
    assert body["seen"] is False
    assert len(body["similar"]) == 8
    assert [f["tmdb_id"] for f in body["loved"]] == [205, 206, 207]
    assert [f["rating"] for f in body["loved"]] == [5.0, 4.5, 4.0]
    assert [f["title"] for f in body["loved"]] == ["Film 205", "Film 206", "Film 207"]
    ids = [f["tmdb_id"] for f in body["similar"]]
    assert 203 in ids and ids[0] == 203  # shared keyword with the diary scores first
    assert not {201, 202, 205, 206, 207} & set(ids)  # seen and dismissed are excluded
    first = body["similar"][0]
    assert first["title"] == "Film 203"
    assert first["film_id"] == film_ids[203]
    assert first["available"] == ["Tubi"]
    assert body["similar"][1]["available"] is None


def test_seen_film_has_no_loved_block(tmp_path: Path) -> None:
    client, hub, _ = make_client(tmp_path)
    with hub.database.connect() as conn:
        source = add_film(conn, 500, rating=5.0)
        for tmdb_id in range(201, 206):
            add_film(conn, tmdb_id, rating=5.0 if tmdb_id == 205 else None)
        library.put_tmdb_meta(conn, [make_meta(i) for i in [500, *range(201, 206)]], NOW)
        seed_neighbors(conn, 500, content=[(i, 0.5) for i in range(201, 206)])

    body = client.get(f"/api/films/{source}/similar").json()
    assert body["seen"] is True
    assert body["loved"] == []
    assert len(body["similar"]) == 4  # 205 is seen, the other four remain


def test_seen_and_dismissed_neighbours_are_excluded(tmp_path: Path) -> None:
    client, hub, _ = make_client(tmp_path)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        for tmdb_id in range(201, 206):
            add_film(conn, tmdb_id)
        library.add_diary_entry(
            conn, library.get_film_by_tmdb(conn, 201)["id"],
            LogRequest(watched_date=date(2026, 12, 1), rating=3.0), origin="app",
        )
        library.upsert_recommendation_exclusion(
            conn, library.get_film_by_tmdb(conn, 202)["id"], "dismissed", NOW
        )
        library.put_tmdb_meta(conn, [make_meta(i) for i in [500, *range(201, 206)]], NOW)
        seed_neighbors(conn, 500, crowd=[(i, 0.5) for i in range(201, 206)])

    body = client.get(f"/api/films/{source}/similar").json()
    assert [f["tmdb_id"] for f in body["similar"]] == [203, 204, 205]


def test_fewer_than_three_neighbours_hides_block_one(tmp_path: Path) -> None:
    client, hub, _ = make_client(tmp_path)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        for tmdb_id in range(201, 205):
            add_film(conn, tmdb_id)
        library.add_diary_entry(
            conn, library.get_film_by_tmdb(conn, 201)["id"],
            LogRequest(watched_date=date(2026, 12, 1), rating=3.0), origin="app",
        )
        library.upsert_recommendation_exclusion(
            conn, library.get_film_by_tmdb(conn, 202)["id"], "dismissed", NOW
        )
        library.put_tmdb_meta(conn, [make_meta(i) for i in [500, *range(201, 205)]], NOW)
        seed_neighbors(conn, 500, crowd=[(i, 0.5) for i in range(201, 205)])

    body = client.get(f"/api/films/{source}/similar").json()
    assert body["similar"] == []


def test_no_active_version_returns_empty_without_error(tmp_path: Path) -> None:
    client, hub, _ = make_client(tmp_path)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
    response = client.get(f"/api/films/{source}/similar")
    assert response.status_code == 200
    assert response.json() == {"seen": False, "similar": [], "loved": []}


def test_unknown_film_is_not_found(tmp_path: Path) -> None:
    client, _, _ = make_client(tmp_path)
    r = client.get("/api/films/999/similar")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


def test_uncached_neighbours_get_justwatch_badges_and_are_cached(tmp_path: Path) -> None:
    jw = FakeJustWatch({
        "Film 201": jw_hit(201, "Film 201", 2000),
        "Film 202": jw_hit(202, "Film 202", 2000),
        "Film 203": jw_hit(203, "Film 203", 2000),
    })
    client, hub, tmdb = make_client(tmp_path, justwatch=jw)
    tmdb.movies[203] = make_details(203, "Film 203", 2000)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        add_film(conn, 201)
        add_film(conn, 202)
        # 203 has no film row: its title/year come from TMDB and the lookup creates the row.
        library.put_tmdb_meta(conn, [make_meta(i) for i in (500, 201, 202, 203)], NOW)
        seed_neighbors(conn, 500, content=[(i, 0.5) for i in (201, 202, 203)])

    body = client.get(f"/api/films/{source}/similar").json()
    assert [f["tmdb_id"] for f in body["similar"]] == [201, 202, 203]
    assert [f["available"] for f in body["similar"]] == [["Tubi"], ["Tubi"], ["Tubi"]]
    assert body["similar"][2]["film_id"] is not None
    assert sorted(jw.search_calls) == ["Film 201", "Film 202", "Film 203"]
    calls = len(jw.search_calls)

    again = client.get(f"/api/films/{source}/similar").json()
    assert [f["available"] for f in again["similar"]] == [["Tubi"], ["Tubi"], ["Tubi"]]
    assert len(jw.search_calls) == calls  # served from the offer cache
    assert sorted(jw.search_calls) == ["Film 201", "Film 202", "Film 203"]


def test_justwatch_failure_is_null_and_no_services_is_empty(tmp_path: Path) -> None:
    jw = FakeJustWatch(
        {
            "Film 201": jw_hit(201, "Film 201", 2000),
            "Film 203": jw_hit(203, "Film 203", 2000, (NETFLIX,)),
        },
        fail={"Film 202"},
    )
    client, hub, _ = make_client(tmp_path, justwatch=jw)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        for tmdb_id in (201, 202, 203):
            add_film(conn, tmdb_id)
        library.put_tmdb_meta(conn, [make_meta(i) for i in (500, 201, 202, 203)], NOW)
        seed_neighbors(conn, 500, content=[(i, 0.5) for i in (201, 202, 203)])

    response = client.get(f"/api/films/{source}/similar")
    assert response.status_code == 200
    body = response.json()
    assert [f["available"] for f in body["similar"]] == [["Tubi"], None, []]


def test_brand_new_tmdb_id_is_supported(tmp_path: Path) -> None:
    fake = FakeEmbedder()
    client, hub, tmdb = make_client(tmp_path)
    hub.neighbors = Neighbors(hub.database.connect, tmdb, lambda: fake)
    with hub.database.connect() as conn:
        source = add_film(conn, 500)
        for tmdb_id in range(201, 205):
            add_film(conn, tmdb_id)
            library.put_tmdb_meta(conn, [make_meta(tmdb_id)], NOW)
    for tmdb_id, keyword in ((500, "zombie"), *((i, "zombie") for i in range(201, 205))):
        tmdb.movies[tmdb_id] = make_details(tmdb_id, f"Film {tmdb_id}", 2020, keywords=((1, keyword),))
    tmdb.recs[500] = [TmdbMovie(i, f"Film {i}", 2020, 7.0, 500, "2020-01-01") for i in range(201, 205)]
    with hub.database.connect() as conn:
        version = art.create_version(conn, NOW)
        vectors = FakeEmbedder().embed([
            film_text(library.FilmMeta.from_details(tmdb.movies[i])) for i in range(201, 205)
        ])
        art.write_embeddings(
            conn, version, [(i, art.pack_vector(v)) for i, v in zip(range(201, 205), vectors)]
        )
        art.activate(conn, version)

    response = client.get(f"/api/films/{source}/similar")
    assert response.status_code == 200
    body = response.json()
    assert body["seen"] is False
    assert [f["tmdb_id"] for f in body["similar"]] == [201, 202, 203, 204]
    assert body["loved"] == []
    assert fake.calls == 1
