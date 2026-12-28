from datetime import date
from pathlib import Path

import pytest

from tvhub import db, library
from tvhub.library import FilmMeta
from tvhub.models import Link, LogRequest, TouTvTitle
from tvhub.resolver import RULES

NOW = "2026-12-16T20:00:00+00:00"
LATER = "2026-12-16T21:00:00+00:00"


@pytest.fixture
def conn(tmp_path: Path):
    c = db.connect(tmp_path / "t.db")
    with c:
        library.sync_services(c, RULES, ["tubi"])
    yield c
    c.close()


def test_tmdb_meta_round_trip(conn) -> None:
    metas = [
        FilmMeta(1, ((10, "Dir"),), ((20, "Actor"),), ((9, "heist"),), ("Crime", "Drama"), "1995-12-15", 7.9, 1234),
        FilmMeta(2, (), (), (), ("Horror",), None, 0.0, 0),
    ]
    with conn:
        library.put_tmdb_meta(conn, metas, NOW)
    assert library.get_tmdb_meta(conn, [1, 2], "2026-12-16T19:00:00+00:00") == {1: metas[0], 2: metas[1]}
    assert library.get_tmdb_meta(conn, [1, 2], LATER) == {}


def test_tmdb_meta_upsert_replaces_every_field(conn) -> None:
    original = FilmMeta(1, ((10, "Dir"),), ((20, "Actor"),), ((9, "heist"),), ("Crime",), "1995-12-15", 7.9, 1234)
    updated = FilmMeta(
        1, ((11, "New Dir"),), ((21, "New Actor"),), ((10, "robbery"),), ("Thriller", "Drama"), "1996-01-02", 8.1, 2000
    )
    with conn:
        library.put_tmdb_meta(conn, [original], NOW)
    with conn:
        library.put_tmdb_meta(conn, [updated], LATER)
    assert library.get_tmdb_meta(conn, [1], NOW) == {1: updated}


def test_put_tmdb_meta_batches_rows_into_one_statement(conn) -> None:
    metas = [FilmMeta(i, (), (), (), (), None, 0.0, 0) for i in range(3)]
    spy = _StatementSpy(conn)
    with conn:
        library.put_tmdb_meta(spy, metas, NOW)
    assert len(spy.writes) == 1
    assert spy.writes[0].count("?") == 30
    with conn:
        library.put_tmdb_meta(spy, [], NOW)
    assert len(spy.writes) == 1


def test_set_justwatch_match_keeps_existing_owner(conn) -> None:
    with conn:
        first = library.find_or_create_film(conn, title="First", year=2000, letterboxd_slug="first")
        second = library.find_or_create_film(conn, title="Second", year=2001, letterboxd_slug="second")
        library.set_justwatch_match(conn, first, "tm99")
        library.set_justwatch_match(conn, second, "tm99")
    assert library.get_film(conn, first)["justwatch_id"] == "tm99"
    row = library.get_film(conn, second)
    assert row["justwatch_id"] is None


def test_add_playlist_entry_appends_once(conn) -> None:
    with conn:
        thing = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        heat = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
        pid = conn.execute(
            "INSERT INTO playlist (name, source) VALUES ('Watchlist', 'letterboxd')"
        ).lastrowid
        assert library.add_playlist_entry(conn, pid, heat, NOW) is True
        assert library.add_playlist_entry(conn, pid, thing, LATER) is True
        assert library.add_playlist_entry(conn, pid, heat, LATER) is False
    entries = library.playlist_entries(conn, pid)
    assert [(e["letterboxd_slug"], e["position"]) for e in entries] == [("heat", 0), ("the-thing", 1)]
    added_at = conn.execute(
        "SELECT added_at FROM playlist_entry WHERE playlist_id = ? AND film_id = ?", (pid, heat)
    ).fetchone()["added_at"]
    assert added_at == NOW  # a repeat add leaves the existing entry alone


def test_create_and_rename_playlist(conn) -> None:
    with conn:
        pid = library.create_playlist(conn, "Noir", "heist classics")
        assert library.get_playlist(conn, pid)["source"] == "local"
        assert library.rename_playlist(conn, pid, "Heist night") is True
    row = library.get_playlist(conn, pid)
    assert (row["name"], row["description"]) == ("Heist night", "heist classics")
    assert library.rename_playlist(conn, 999, "x") is False


def test_delete_playlist_removes_its_entries(conn) -> None:
    with conn:
        film = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
        pid = library.create_playlist(conn, "Doomed", None)
        library.add_playlist_entry(conn, pid, film, NOW)
        assert library.delete_playlist(conn, pid) is True
    assert conn.execute("SELECT COUNT(*) FROM playlist_entry WHERE playlist_id = ?", (pid,)).fetchone()[0] == 0
    assert library.get_playlist(conn, pid) is None
    assert library.delete_playlist(conn, pid) is False


def test_move_playlist_entry_reorders(conn) -> None:
    with conn:
        films = [
            library.find_or_create_film(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = library.create_playlist(conn, "Reorder", None)
        for f in films:
            library.add_playlist_entry(conn, pid, f, NOW)
        # move last (Thief) to front
        assert library.move_playlist_entry(conn, pid, films[2], 0) is True
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["thief", "heat", "ronin"]
    with conn:
        # move first back to the end (position 2)
        assert library.move_playlist_entry(conn, pid, films[2], 2) is True
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["heat", "ronin", "thief"]
    with conn:
        assert library.move_playlist_entry(conn, pid, 999, 0) is False


def test_move_playlist_entry_clamps_position(conn) -> None:
    with conn:
        films = [
            library.find_or_create_film(conn, title=t, year=1995, letterboxd_slug=t.lower())
            for t in ("Heat", "Ronin", "Thief")
        ]
        pid = library.create_playlist(conn, "Clamp", None)
        for f in films:
            library.add_playlist_entry(conn, pid, f, NOW)
        library.move_playlist_entry(conn, pid, films[0], 99)  # past the end -> last
    assert [e["letterboxd_slug"] for e in library.playlist_entries(conn, pid)] == ["ronin", "thief", "heat"]


def test_sync_services_seeds_only_on_fresh_db(conn) -> None:
    tubi = library.get_service(conn, "tubi")
    assert (tubi.subscribed, tubi.priority, tubi.channel_id) == (True, 0, "41468")
    # A second sync with a different seed must NOT clobber the existing selection.
    with conn:
        library.sync_services(conn, RULES, ["prime"])
    assert library.get_service(conn, "tubi").subscribed is True
    assert library.get_service(conn, "prime").subscribed is False


def test_set_subscribed_orders_and_clears(conn) -> None:
    with conn:
        library.set_subscribed(conn, ["crave", "tubi"])
    assert [s.id for s in library.list_services(conn, subscribed_only=True)] == ["crave", "tubi"]
    assert library.get_service(conn, "tubi").priority == 1
    with conn:
        library.set_subscribed(conn, [])
    assert library.list_services(conn, subscribed_only=True) == []
    assert library.get_service(conn, "tubi").priority == 1000


def test_sync_services_does_not_reseed_cleared_selection(conn) -> None:
    with conn:
        library.set_subscribed(conn, [])
    with conn:
        library.sync_services(conn, RULES, ["tubi", "prime"])
    assert library.list_services(conn, subscribed_only=True) == []


def test_sync_services_rejects_unknown(conn) -> None:
    with pytest.raises(ValueError, match="netflix"):
        library.sync_services(conn, RULES, ["netflix"])


def test_session_lifecycle(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        s1 = library.create_session(conn, fid, "tubi", "deep_link", NOW)
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
    latest = library.latest_open_session(conn)
    assert latest["id"] == s2 and latest["title"] == "The Thing" and latest["launch_check"] == "pending"
    with conn:
        library.set_launch_check(conn, s2, "ok")
        library.update_session_progress(conn, s2, 61, 6540)
        library.close_session(conn, s2, "unfinished", LATER)
    row = library.get_session(conn, s2)
    assert (row["status"], row["launch_check"], row["last_position_s"], row["duration_s"], row["ended_at"]) == (
        "unfinished", "ok", 61, 6540, LATER,
    )
    assert library.latest_open_session(conn)["id"] == s1
    assert library.get_session(conn, 999) is None


def test_session_rows_carry_year_channel_and_runtime(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        conn.execute("UPDATE film SET runtime = 91 WHERE id = ?", (fid,))
        sid = library.create_session(conn, fid, "tubi", "open", NOW, channel_id="41468")
    row = library.get_session(conn, sid)
    assert (row["year"], row["channel_id"], row["runtime"]) == (1982, "41468", 91)


def test_unfinished_sessions_are_latest_unfinished_per_film(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        s1 = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, s1, "unfinished", NOW)
    assert [r["id"] for r in library.unfinished_sessions(conn)] == [s1]
    with conn:
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
    # the latest session is open, not unfinished: the film leaves Continue watching
    assert library.unfinished_sessions(conn) == []
    with conn:
        library.close_session(conn, s2, "unfinished", LATER)
    assert [r["id"] for r in library.unfinished_sessions(conn)] == [s2]  # the latest session wins


def test_unfinished_sessions_lists_each_film_once(conn) -> None:
    with conn:
        a = library.find_or_create_film(conn, title="Alien", year=1979, letterboxd_slug="alien")
        b = library.find_or_create_film(conn, title="Aliens", year=1986, letterboxd_slug="aliens")
        sa = library.create_session(conn, a, "tubi", "open", NOW)
        sb = library.create_session(conn, b, "tubi", "open", NOW)
        library.close_session(conn, sa, "unfinished", NOW)
        library.close_session(conn, sb, "unfinished", LATER)
    assert [r["id"] for r in library.unfinished_sessions(conn)] == [sb, sa]  # most recent first


def test_close_unfinished_sessions(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        s1 = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, s1, "unfinished", NOW)
        s2 = library.create_session(conn, fid, "tubi", "open", LATER)
        library.close_session(conn, s2, "unfinished", LATER)
        n = library.close_unfinished_sessions(conn, fid, LATER, except_id=s1)
    assert n == 1
    assert library.get_session(conn, s1)["status"] == "unfinished"
    assert library.get_session(conn, s2)["status"] == "finished"


def test_close_unfinished_sessions_without_exception_closes_all(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        s1 = library.create_session(conn, fid, "tubi", "open", NOW)
        library.close_session(conn, s1, "unfinished", NOW)
        n = library.close_unfinished_sessions(conn, fid, LATER)
    assert n == 1
    assert library.unfinished_sessions(conn) == []


def test_delete_unfinished_sessions_keeps_finished(conn) -> None:
    with conn:
        a = library.find_or_create_film(conn, title="Alien", year=1979, letterboxd_slug="alien")
        b = library.find_or_create_film(conn, title="Aliens", year=1986, letterboxd_slug="aliens")
        sa = library.create_session(conn, a, "tubi", "open", NOW)
        library.close_session(conn, sa, "unfinished", NOW)
        sb = library.create_session(conn, b, "tubi", "open", NOW)
        library.close_session(conn, sb, "unfinished", NOW)
        sf = library.create_session(conn, a, "tubi", "open", LATER)
        library.close_session(conn, sf, "finished", LATER)
        n = library.delete_unfinished_sessions(conn, [a, b])
    assert n == 2
    assert library.get_session(conn, sa) is None
    assert library.get_session(conn, sb) is None
    assert library.get_session(conn, sf)["status"] == "finished"


def test_diary_pending_roundtrip(conn) -> None:
    req = LogRequest(date(2026, 12, 16), rating=4.5, review="Wow", liked=True, tags=("horror", "remake"))
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        library.add_diary_entry(conn, fid, req, origin="app")
        e2 = library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 17)), origin="app")
        library.mark_synced(conn, e2, NOW)
    assert library.list_diary(conn)[0]["lb_sync_state"] == "synced"


def test_rewatch_overwrites_latest_entry_and_queues_letterboxd_edit(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="Inland Empire", year=2006, letterboxd_slug="inland-empire")
        old = library.add_diary_entry(conn, fid, LogRequest(date(2019, 6, 3), rating=4.5, review="Old"), origin="app")
        latest = library.add_diary_entry(conn, fid, LogRequest(date(2020, 1, 1), rating=4.0), origin="app")
        library.mark_synced(conn, latest, NOW, lb_entry_id="abc")
        again = library.add_diary_entry(
            conn, fid, LogRequest(date(2026, 12, 20), rating=5.0, liked=True, rewatch=True, review="New"), origin="app"
        )
    assert again == latest
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM diary_entry WHERE film_id = ?", (fid,))}
    assert set(rows) == {old, latest}
    row = rows[latest]
    assert (row["watched_date"], row["rating"], row["liked"], row["rewatch"], row["review_text"]) == (
        "2026-12-20", 5.0, 1, 1, "New",
    )
    assert (row["lb_sync_state"], row["lb_entry_id"]) == ("dirty", "abc")
    assert rows[old]["rating"] == 4.5


def test_rewatch_adds_an_entry_when_none_is_left(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
        first = library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 1), rewatch=True), origin="app")
        library.delete_diary_entry(conn, first)
        second = library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 2), rewatch=True), origin="app")
    assert second != first
    assert library.log_result(conn, second)["lb_sync_state"] == "pending"


def test_find_or_create_film_creates_stub_and_keeps_existing(conn) -> None:
    with conn:
        existing = library.find_or_create_film(conn, title="The Thing", year=1982, letterboxd_slug="the-thing")
        same = library.find_or_create_film(conn, title="Other title", year=1900, letterboxd_slug="the-thing")
        stub = library.find_or_create_film(conn, title="Heat", year=1995, letterboxd_slug="heat")
    assert same == existing
    row = library.get_film(conn, existing)
    assert (row["title"], row["fetched_at"]) == ("The Thing", library.STUB_FETCHED_AT)
    new = library.get_film(conn, stub)
    assert (new["title"], new["year"], new["fetched_at"]) == ("Heat", 1995, library.STUB_FETCHED_AT)


def test_sync_services_keeps_discovered_channel(conn) -> None:
    with conn:
        library.sync_services(conn, RULES, ["tubi", "crave"])
        library.set_channel_id(conn, "crave", "12345")
        library.sync_services(conn, RULES, ["tubi", "crave"])
    assert library.get_service(conn, "crave").channel_id == "12345"


def test_links_by_tmdb_groups_stored_links(conn) -> None:
    with conn:
        fid = library.find_or_create_film(conn, title="The Thing", year=1982, tmdb_id=1091, letterboxd_slug="the-thing")
        library.upsert_auto_link(conn, fid, "tubi", "675222", "movie")
    tmdb = library.get_film(conn, fid)["tmdb_id"]
    assert library.links_by_tmdb(conn, [tmdb, 999]) == {tmdb: [Link("tubi", "675222", "movie", "auto")]}
    assert library.links_by_tmdb(conn, []) == {}


class _StatementSpy:
    def __init__(self, inner) -> None:
        self._inner = inner
        self.statements: list[str] = []

    def execute(self, sql, params=()):
        self.statements.append(sql)
        return self._inner.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._inner, name)

    @property
    def writes(self) -> list[str]:
        return [s for s in self.statements if s.lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))]


def _toutv_titles(count: int, prefix: str = "") -> list[TouTvTitle]:
    return [
        TouTvTitle("film" if i % 2 else "serie", f"{prefix}slug-{i}", str(i), f"Title {i}", f"Info {i}", "Member",
                   tmdb_id=100 + i)
        for i in range(count)
    ]


def test_toutv_matches_and_slug_for_tmdb(conn) -> None:
    titles = [
        TouTvTitle("film", "tootsie", "1", "Tootsie", "", "Member", tmdb_id=10661, year=1982, poster_url="p.jpg"),
        TouTvTitle("film", "unmatched", "2", "Unmatched", "", "Member"),
        TouTvTitle("serie", "antigang", "3", "Antigang", "", "Member"),
    ]
    library.replace_toutv_titles(conn, titles, NOW)
    assert library.toutv_matches(conn) == {("film", "tootsie"): (10661, 1982, "p.jpg")}
    assert library.toutv_slug_for_tmdb(conn, 10661) == "tootsie"
    assert library.toutv_slug_for_tmdb(conn, 9999) is None


def test_replace_toutv_titles_skips_writes_when_catalog_unchanged(conn) -> None:
    titles = _toutv_titles(5)
    with conn:
        library.replace_toutv_titles(conn, titles, NOW)
    spy = _StatementSpy(conn)
    library.replace_toutv_titles(spy, titles, LATER)
    assert spy.writes == []
    rows = conn.execute("SELECT fetched_at FROM toutv_title").fetchall()
    assert {r["fetched_at"] for r in rows} == {NOW}


def test_replace_toutv_titles_batches_large_catalog_into_few_statements(conn) -> None:
    titles = _toutv_titles(250)
    spy = _StatementSpy(conn)
    with conn:
        library.replace_toutv_titles(spy, titles, NOW)
    assert len(spy.writes) <= 4
    rows = library.list_toutv_titles(conn, "film")
    assert [r["slug"] for r in rows] == [t.slug for t in titles if t.kind == "film"]


def test_replace_toutv_titles_replaces_reordered_and_changed_catalog(conn) -> None:
    first = _toutv_titles(4)
    changed = [
        TouTvTitle("film", "new", "9", "New", "Drame | 90 min", "Premium"),
        first[3],
        TouTvTitle(first[0].kind, first[0].slug, first[0].key, "Renamed", first[0].info, first[0].tier),
    ]
    with conn:
        library.replace_toutv_titles(conn, first, NOW)
        library.replace_toutv_titles(conn, changed, LATER)
    rows = conn.execute(
        "SELECT kind, slug, key, title, info, tier, fetched_at FROM toutv_title ORDER BY rowid"
    ).fetchall()
    assert [tuple(r) for r in rows] == [
        (t.kind, t.slug, t.key, t.title, t.info, t.tier, LATER) for t in changed
    ]


def test_diary_entry_removes_film_from_all_playlists(tmp_path) -> None:
    conn = db.connect(tmp_path / "t.db")
    try:
        film = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348)
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        other = library.local_playlist_id(conn, "Other")
        library.add_playlist_entry(conn, wl, film, NOW)
        library.add_playlist_entry(conn, other, film, NOW)
        library.add_diary_entry(conn, film, LogRequest(date(2026, 12, 1)), "app")
        assert [r["id"] for r in library.playlist_entries(conn, wl)] == []
        assert [r["id"] for r in library.playlist_entries(conn, other)] == []
    finally:
        conn.close()


def test_abandoned_entry_keeps_film_in_watchlist(tmp_path) -> None:
    conn = db.connect(tmp_path / "t.db")
    try:
        film = library.find_or_create_film(conn, title="Alien", year=1979, tmdb_id=348)
        wl = library.local_playlist_id(conn, library.WATCHLIST)
        library.add_playlist_entry(conn, wl, film, NOW)
        library.add_diary_entry(conn, film, LogRequest(date(2026, 12, 1), tags=("abandoned",)), "app")
        assert [r["id"] for r in library.playlist_entries(conn, wl)] == [film]
    finally:
        conn.close()
def test_upsert_recommendation_exclusions_batches_and_shown_never_downgrades(conn) -> None:
    active_expiry = "2027-01-01T00:00:00+00:00"
    expired_expiry = "2026-12-01T00:00:00+00:00"
    with conn:
        films = [
            library.find_or_create_film(conn, title=f"Film {i}", year=2000, tmdb_id=i)
            for i in range(6)
        ]
        library.upsert_recommendation_exclusion(conn, films[0], "seen", NOW, None)
        library.upsert_recommendation_exclusion(conn, films[1], "dismissed", NOW, None)
        library.upsert_recommendation_exclusion(conn, films[2], "not_seen", NOW, active_expiry)
        library.upsert_recommendation_exclusion(conn, films[3], "not_seen", NOW, expired_expiry)
        library.upsert_recommendation_exclusion(conn, films[4], "shown", NOW, LATER)
    spy = _StatementSpy(conn)
    with conn:
        library.upsert_recommendation_exclusions(spy, films, "shown", LATER, LATER)
    assert len(spy.writes) == 1
    rows = conn.execute(
        "SELECT film_id, kind, created_at, expires_at FROM recommendation_exclusion"
    ).fetchall()
    by_film = {r["film_id"]: r for r in rows}
    assert (by_film[films[0]]["kind"], by_film[films[0]]["created_at"]) == ("seen", NOW)
    assert (by_film[films[1]]["kind"], by_film[films[1]]["created_at"]) == ("dismissed", NOW)
    assert (
        by_film[films[2]]["kind"],
        by_film[films[2]]["created_at"],
        by_film[films[2]]["expires_at"],
    ) == ("not_seen", NOW, active_expiry)
    assert (
        by_film[films[3]]["kind"],
        by_film[films[3]]["created_at"],
        by_film[films[3]]["expires_at"],
    ) == ("shown", LATER, LATER)
    assert (
        by_film[films[4]]["kind"],
        by_film[films[4]]["created_at"],
        by_film[films[4]]["expires_at"],
    ) == ("shown", LATER, LATER)
    assert (by_film[films[5]]["kind"], by_film[films[5]]["expires_at"]) == ("shown", LATER)

    explicit_at = "2027-01-01T00:00:00+00:00"
    with conn:
        library.upsert_recommendation_exclusions(conn, [films[0]], "not_seen", explicit_at, LATER)
    row = conn.execute(
        "SELECT kind, created_at, expires_at FROM recommendation_exclusion WHERE film_id = ?",
        (films[0],),
    ).fetchone()
    assert (row["kind"], row["created_at"], row["expires_at"]) == ("not_seen", explicit_at, LATER)


def _item(conn, film_id: int, batch_id: int) -> int:
    library.add_recommendation_items(conn, batch_id, [library.ItemRow(
        position=1, film_id=film_id, title="T", year=2000, poster_url=None, available=None,
        source="tmdb", score=50.0, pool_score=None, llm_confidence=None, reason="r", slot="gem",
        taste_score=50.0, director_boost=0.0, llm_rank_score=None, vote_average=7.0, vote_count=500,
    )])
    return conn.execute("SELECT MAX(id) FROM recommendation_item").fetchone()[0]


def test_new_feedback_clears_the_reason(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
        film = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        item = _item(conn, film, batch)
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-10T00:00:00+00:00")
        library.set_feedback_reason(conn, item, "weak")
        library.set_recommendation_feedback(conn, item, "not_seen", "2026-12-11T00:00:00+00:00")
    assert library.get_recommendation_item(conn, item)["feedback_reason"] is None


def test_duplicate_dismissal_preserves_reason(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
        film = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        item = _item(conn, film, batch)
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-10T00:00:00+00:00")
        library.set_feedback_reason(conn, item, "weak")
        # duplicate/retried dismissal arrives
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-11T00:00:00+00:00")
    assert library.get_recommendation_item(conn, item)["feedback_reason"] == "weak"


def test_feedback_reason_only_writes_while_dismissed(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
        film = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        item = _item(conn, film, batch)
        library.set_recommendation_feedback(conn, item, "dismissed", "2026-12-10T00:00:00+00:00")
        assert library.set_feedback_reason(conn, item, "weak") == 1
        library.set_recommendation_feedback(conn, item, "not_seen", "2026-12-11T00:00:00+00:00")
        assert library.set_feedback_reason(conn, item, "weak") == 0
    assert library.get_recommendation_item(conn, item)["feedback_reason"] is None


def test_want_films_are_listed_and_not_excluded(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        film = library.find_or_create_film(conn, title="Wanted", year=1999, tmdb_id=21)
        library.record_session_answer(conn, film, "want", "2026-12-01T00:00:00+00:00")
    assert [(r["tmdb_id"], r["title"]) for r in library.want_films(conn)] == [(21, "Wanted")]
    tmdb_ids, titles = library.excluded_film_ids(
        conn, include_recommendation_exclusions_after="2026-12-20T00:00:00+00:00"
    )
    assert 21 not in tmdb_ids and "wanted" not in titles


def test_want_films_include_all_playlists_once_answers_first(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        answered = library.find_or_create_film(conn, title="Answered", year=1999, tmdb_id=21)
        listed = library.find_or_create_film(conn, title="Listed", year=1990, tmdb_id=22)
        other = library.find_or_create_film(conn, title="Other", year=1991, tmdb_id=23)
        library.record_session_answer(conn, answered, "want", "2026-12-01T00:00:00+00:00")
        picks = library.local_playlist_id(conn, "Fantasia picks")
        library.add_playlist_entry(conn, picks, listed, "2026-12-01T00:00:00+00:00")
        library.add_playlist_entry(conn, picks, answered, "2026-12-01T00:00:00+00:00")
        library.add_playlist_entry(conn, library.local_playlist_id(conn, "Unrelated"), other, "2026-12-01T00:00:00+00:00")
    rows = library.want_films(conn)
    assert [(r["tmdb_id"], r["source"]) for r in rows] == [
        (21, None),
        (22, "Fantasia picks"),
        (23, "Unrelated"),
    ]


def test_watched_films_flags_abandoned(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "l.db")
    with conn:
        quit_ = library.find_or_create_film(conn, title="Quit", year=2000, tmdb_id=31)
        kept = library.find_or_create_film(conn, title="Kept", year=2000, tmdb_id=32)
        library.add_diary_entry(conn, quit_, LogRequest(watched_date=date(2026, 12, 1), rating=4.0,
                                                        tags=("abandoned",)), origin="app")
        library.add_diary_entry(conn, kept, LogRequest(watched_date=date(2026, 12, 1), rating=4.0), origin="app")
    flags = {r["tmdb_id"]: r["abandoned"] for r in library.watched_films(conn)}
    assert flags == {31: 1, 32: 0}


def test_device_upsert_and_list(conn) -> None:
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", name="Salon", location="Home", model="Sharp", now=NOW)
    rows = library.list_devices(conn)
    assert len(rows) == 1
    assert (rows[0]["name"], rows[0]["location"], rows[0]["model"]) == ("Salon", "Home", "Sharp")
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", location="Mom's Home", now=LATER)
    row = library.list_devices(conn)[0]
    assert (row["name"], row["location"], row["model"], row["updated_at"]) == ("Salon", "Mom's Home", "Sharp", LATER)


def test_device_delete(conn) -> None:
    with conn:
        library.upsert_device(conn, "aa:bb:cc:dd:ee:ff", now=NOW)
        library.delete_device(conn, "aa:bb:cc:dd:ee:ff")
    assert library.list_devices(conn) == []

def _pool_row(film_id: int, tmdb_id: int | None, **overrides) -> library.PoolRow:
    values = dict(
        film_id=film_id,
        tmdb_id=tmdb_id,
        title=f"Film {film_id}",
        year=2000,
        slot="new",
        source="both",
        taste_score=61.5,
        director_boost=2.0,
        code_score=50.0,
        llm_rank_score=7.25,
        reason="because",
        available="tubi",
        gathered_at=NOW,
    )
    values.update(overrides)
    return library.PoolRow(**values)


def test_bank_pool_films_round_trip_preserves_fields(conn) -> None:
    with conn:
        a = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        b = library.find_or_create_film(conn, title="B", year=2001, tmdb_id=12)
        row_a = _pool_row(a, 11, code_score=50.0)
        row_b = _pool_row(
            b,
            12,
            title="B",
            year=2001,
            slot="gem",
            source="llm",
            taste_score=None,
            director_boost=None,
            code_score=80.0,
            llm_rank_score=None,
            reason=None,
            available=None,
            gathered_at=NOW,
        )
        library.bank_pool_films(conn, [row_a, row_b])
    rows = library.pool_films(conn, "2026-12-16T19:00:00+00:00")
    assert [r["film_id"] for r in rows] == [b, a]
    assert tuple(rows[0]) == row_b
    assert tuple(rows[1]) == row_a
    assert library.pool_films(conn, LATER) == []
    assert library.pool_count(conn) == 2
    assert library.pool_film_ids(conn) == {a, b}


def test_bank_pool_films_upserts_existing_film(conn) -> None:
    with conn:
        a = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        library.bank_pool_films(conn, [_pool_row(a, 11)])
        library.bank_pool_films(
            conn, [_pool_row(a, 99, title="Updated", code_score=90.0, gathered_at=LATER)]
        )
    assert library.pool_count(conn) == 1
    row = library.pool_films(conn, NOW)[0]
    assert (row["film_id"], row["tmdb_id"], row["title"], row["code_score"], row["gathered_at"]) == (
        a,
        99,
        "Updated",
        90.0,
        LATER,
    )


def test_delete_pool_films_removes_only_given_ids(conn) -> None:
    with conn:
        a = library.find_or_create_film(conn, title="A", year=2000, tmdb_id=11)
        b = library.find_or_create_film(conn, title="B", year=2000, tmdb_id=12)
        c = library.find_or_create_film(conn, title="C", year=2000, tmdb_id=13)
        library.bank_pool_films(conn, [_pool_row(a, 11), _pool_row(b, 12), _pool_row(c, 13)])
        library.delete_pool_films(conn, [a, a, b])
    assert library.pool_film_ids(conn) == {c}
    assert library.pool_count(conn) == 1


def test_drop_stale_pool_removes_old_rows_only(conn) -> None:
    with conn:
        old = library.find_or_create_film(conn, title="Old", year=2000, tmdb_id=11)
        fresh = library.find_or_create_film(conn, title="Fresh", year=2000, tmdb_id=12)
        library.bank_pool_films(
            conn,
            [
                _pool_row(old, 11, gathered_at="2026-12-01T00:00:00+00:00"),
                _pool_row(fresh, 12, gathered_at=NOW),
            ],
        )
        removed = library.drop_stale_pool(conn, "2026-12-10T00:00:00+00:00")
    assert removed == 1
    assert library.pool_film_ids(conn) == {fresh}


def test_bank_and_delete_pool_films_use_chunked_statements(conn) -> None:
    with conn:
        films = [
            library.find_or_create_film(conn, title=f"F{i}", year=2000, tmdb_id=1000 + i)
            for i in range(101)
        ]
        rows = [_pool_row(film, 1000 + i) for i, film in enumerate(films)]
        spy = _StatementSpy(conn)
        with conn:
            library.bank_pool_films(spy, rows)
        assert len(spy.writes) == 2
        assert library.pool_count(conn) == 101
        spy = _StatementSpy(conn)
        with conn:
            library.delete_pool_films(spy, films)
        assert len(spy.writes) == 2
        assert library.pool_count(conn) == 0


def test_film_offer_round_trip_and_freshness(conn) -> None:
    assert library.get_film_offer(conn, "jw1", NOW) is None
    with conn:
        library.put_film_offer(conn, "jw1", '{"offers":[]}', NOW)
    assert library.get_film_offer(conn, "jw1", "2026-12-16T19:00:00+00:00") == '{"offers":[]}'
    assert library.get_film_offer(conn, "jw1", LATER) is None
    assert library.get_film_offer(conn, "missing", "2026-12-16T19:00:00+00:00") is None
    with conn:
        library.put_film_offer(conn, "jw1", '{"offers":[1]}', LATER)
    assert library.get_film_offer(conn, "jw1", NOW) == '{"offers":[1]}'


def test_film_offer_details_survive_offers_only_write(conn) -> None:
    with conn:
        library.put_film_offer(conn, "jw1", '{"offers":[]}', NOW, details='{"genres":["Horror"]}')
        library.put_film_offer(conn, "jw1", '{"offers":[1]}', LATER)
    assert library.get_film_offer(conn, "jw1", NOW) == '{"offers":[1]}'
    assert library.get_film_offer_row(conn, "jw1", NOW)["details"] == '{"genres":["Horror"]}'


def test_tmdb_miss_round_trip_and_ttl(conn) -> None:
    assert library.get_tmdb_miss(conn, "tt123", NOW) is False
    with conn:
        library.put_tmdb_miss(conn, "tt123", NOW)
    assert library.get_tmdb_miss(conn, "tt123", "2026-12-16T19:00:00+00:00") is True
    assert library.get_tmdb_miss(conn, "tt123", LATER) is False
    assert library.get_tmdb_miss(conn, "other", "2026-12-16T19:00:00+00:00") is False
    with conn:
        library.put_tmdb_miss(conn, "tt123", LATER)
    assert library.get_tmdb_miss(conn, "tt123", NOW) is True


def test_playlist_entries_pages(conn) -> None:
    with conn:
        ids = [library.find_or_create_film(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(4)]
        pid = library.local_playlist_id(conn, "Page Test")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    assert library.count_playlist_entries(conn, pid) == 4
    first = library.playlist_entries(conn, pid, offset=0, limit=2)
    second = library.playlist_entries(conn, pid, offset=2, limit=2)
    assert [e["letterboxd_slug"] for e in first] == ["f0", "f1"]
    assert [e["letterboxd_slug"] for e in second] == ["f2", "f3"]


def test_playlist_entries_no_limit_returns_all(conn) -> None:
    with conn:
        ids = [library.find_or_create_film(conn, title=f"F{n}", year=2000 + n, letterboxd_slug=f"f{n}")
               for n in range(3)]
        pid = library.local_playlist_id(conn, "All")
        for fid in ids:
            library.add_playlist_entry(conn, pid, fid, NOW)
    assert len(library.playlist_entries(conn, pid)) == 3


def test_diary_pages(conn) -> None:
    with conn:
        for n in range(5):
            fid = library.find_or_create_film(conn, title=f"Film {n}", year=2000 + n, letterboxd_slug=f"film-{n}")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 12, 20 - n)), origin="app")
    assert library.count_diary(conn) == 5
    first = library.list_diary(conn, offset=0, limit=2)
    second = library.list_diary(conn, offset=2, limit=2)
    assert len(first) == 2 and len(second) == 2
    assert first[0]["id"] != second[0]["id"]


def test_seed_films_has_no_limit_and_keeps_five_star_films_only(conn) -> None:
    with conn:
        for n in range(35):
            fid = library.find_or_create_film(conn, title=f"Fav {n}", year=2000, tmdb_id=n + 1)
            library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 1), rating=5.0), origin="app")
        lesser = library.find_or_create_film(conn, title="Lesser", year=2000, tmdb_id=100)
        library.add_diary_entry(conn, lesser, LogRequest(date(2026, 12, 1), rating=4.0), origin="app")
    assert {r["tmdb_id"] for r in library.seed_films(conn)} == set(range(1, 36))


def test_positive_tmdb_ids_uses_labels(conn) -> None:
    cases = [
        (11, dict(rating=5.0)),                   # 5★ -> positive
        (12, dict(rating=3.0)),                   # 3★ -> positive
        (13, dict(liked=True)),                   # liked unrated -> positive
        (14, dict(rating=2.0)),                   # 2★ -> negative
        (15, dict(rating=4.0, tags=("abandoned",))),  # abandoned -> negative
        (16, {}),                                 # unrated -> no label
    ]
    with conn:
        for tmdb_id, kwargs in cases:
            fid = library.find_or_create_film(conn, title=f"Film {tmdb_id}", year=2000, tmdb_id=tmdb_id)
            library.add_diary_entry(conn, fid, LogRequest(date(2026, 12, 1), **kwargs), origin="app")
    assert sorted(library.positive_tmdb_ids(conn)) == [11, 12, 13]


def test_refill_count(conn) -> None:
    assert library.refill_count(conn) == 0
    library.log_refill(conn, "2026-12-28T00:00:00+00:00", [1])
    library.log_refill(conn, "2026-12-28T01:00:00+00:00", [2])
    assert library.refill_count(conn) == 2


def test_toutv_titles_pages(conn) -> None:
    titles = [
        TouTvTitle("film", f"slug{n}", f"key{n}", f"Title {n}", "info", "tier") for n in range(6)
    ]
    with conn:
        library.replace_toutv_titles(conn, titles, NOW)
    assert library.count_toutv_titles(conn, "film") == 6
    page = library.list_toutv_titles(conn, "film", offset=0, limit=4)
    assert len(page) == 4
    assert library.list_toutv_titles(conn, "film", offset=4, limit=4)[0]["slug"] == "slug4"
