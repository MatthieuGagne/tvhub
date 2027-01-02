from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from hubs import build_hub
from stub_justwatch import StubJustWatch
from stub_youtube import StubYouTube
from stub_tmdb import StubTmdb
from tvhub import db, diary_entry, identity, idempotency, library, offers, play_session
from tvhub.core import Conflict, Hub, NotFound
from tvhub.playback import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    FilmTarget,
    press_post_launch_key,
)
from tvhub.justwatch import JustWatchDetails, JustWatchError
from tvhub.letterboxd import Letterboxd, LbdError
from tvhub.models import LogRequest, RentalOffer, SearchHit, StreamOffer, YouTubeVideo
from tvhub.pluto import Pluto
from tvhub.resolver import rule_for
from tvhub.roku import Roku
from tvhub.schemas import CurrentSessions, MyEntry, RentalOffer as RentalOfferSchema, SessionLibrary, SyncReport
from tvhub.tmdb import TmdbDetails
from tvhub.youtube import YOUTUBE_MOVIES_CHANNEL

PRIME_GTI = "amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2"
FIXTURES = Path(__file__).parent / "fixtures"
FILM_JSON = (FIXTURES / "lbd_film_notld.json").read_text(encoding="utf-8")
PAGE_HTML = '<body class="film" data-tmdb-id="10331" data-tmdb-type="movie">'
SLUG = "night-of-the-living-dead"
SEED_TITLE = "Night of the Living Dead"
SEED_YEAR = 1968
SEED_TMDB = 10331
TMDB_REF = f"tmdb:{SEED_TMDB}"


def seed_slug(hub: Hub) -> int:
    with hub.database.connect() as conn:
        return identity.find_or_create(
            conn, title=SEED_TITLE, year=SEED_YEAR, tmdb_id=SEED_TMDB, letterboxd_slug=SLUG,
        )


class Runner:
    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.fail_log = False

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[0] == "film":
            return FILM_JSON
        if args[0] == "whoami":
            return '{"username": "tester"}'
        if args[0] == "web":
            return PAGE_HTML
        if args[0] == "log":
            if self.fail_log:
                raise LbdError("log", "session expired")
            return ""
        raise AssertionError(args)


@pytest.fixture
def env(tmp_path: Path):
    fake = FakeRoku()
    runner = Runner()
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db",
        ["tubi", "prime"],
        letterboxd=Letterboxd(runner),
        justwatch=StubJustWatch(),
        roku=lambda: Roku("10.0.0.5", transport=fake.transport),
        now=lambda: "2026-12-16T20:00:00+00:00",
        sleep=sleeps.append,
        letterboxd_sync=True,
    )
    hub.startup()
    seed_slug(hub)
    return hub, fake, runner, sleeps


def film_id(hub: Hub) -> int:
    seed_slug(hub)
    return hub.film_detail(TMDB_REF).film.id


def start_session(hub: Hub, film_id: int, service_id: str = "tubi", kind: str = "open") -> int:
    launch = hub.start(FilmTarget(film_id, service_id, kind))
    assert launch.session_id is not None
    return launch.session_id


def film_offer_row(hub: Hub):
    with hub.database.connect() as conn:
        return conn.execute("SELECT offers, fetched_at FROM film_offer").fetchone()


def expire_film_offers(hub: Hub) -> None:
    with hub.database.connect() as conn:
        conn.execute("UPDATE film_offer SET fetched_at = '2000-01-01T00:00:00+00:00'")


def test_startup_resolves_crave_channel_from_apps(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "crave"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
    )
    hub.startup()
    conn = db.connect(tmp_path / "t.db")
    assert library.get_service(conn, "crave").channel_id == "99999"
    conn.close()


def test_startup_survives_tv_down_and_crave_has_no_plan(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.down = True
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "crave"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
    )
    hub.startup()  # must not raise
    seed_slug(hub)
    services = [p.service_id for p in hub.film_detail(TMDB_REF).plans]
    assert services == ["tubi"]  # Crave has no channel id yet, so no plan


def test_film_detail_returns_tubi_plan(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(TMDB_REF)
    assert detail.film.title == "Night of the Living Dead"
    assert [(p.service_id, p.kind, p.content_id) for p in detail.plans] == [
        ("tubi", "deep_link", "675222"), ("prime", "deep_link", PRIME_GTI)
    ]
    assert [w.model_dump() for w in detail.where_to_watch] == [
        {"service_name": "Tubi", "subscribed": True, "vf": False},
        {"service_name": "Prime Video", "subscribed": True, "vf": False},
        {"service_name": "Crave", "subscribed": False, "vf": False},
        {"service_name": "Netflix", "subscribed": False, "vf": False},
    ]
    assert (detail.film.tmdb_id, detail.film.justwatch_id) == (10331, "tm1")


def test_film_detail_plans_carry_target_url(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(TMDB_REF)
    assert [(p.service_id, p.target_url) for p in detail.plans] == [
        ("tubi", "https://tubitv.com/movies/675222"),
        ("prime", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2"),
    ]


def test_film_detail_manual_link_has_no_target_url(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.database.path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'tubi', '999', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hub.justwatch.offer_list = []
    expire_film_offers(hub)
    assert [(p.service_id, p.target_url) for p in hub.film_detail(TMDB_REF).plans] == [("tubi", None)]


def test_film_detail_drops_stored_auto_link_when_offer_disappears(env) -> None:
    hub, *_ = env
    assert [p.service_id for p in hub.film_detail(TMDB_REF).plans][:1] == ["tubi"]
    hub.justwatch.offer_list = [o for o in hub.justwatch.offer_list if o.service_id != "tubitv"]
    expire_film_offers(hub)
    assert "tubi" not in [p.service_id for p in hub.film_detail(TMDB_REF).plans]


def test_film_detail_keeps_manual_link_without_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.database.path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'tubi', '999', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hub.justwatch.offer_list = []
    expire_film_offers(hub)
    plans = hub.film_detail(TMDB_REF).plans
    assert [(p.service_id, p.link_source, p.content_id) for p in plans] == [("tubi", "manual", "999")]


TMDB_POSTER = "https://image.tmdb.org/t/p/w342/notld.jpg"


def tmdb_hub(tmp_path: Path, jw: StubJustWatch | None = None) -> Hub:
    tmdb = StubTmdb()
    tmdb.movies[SEED_TMDB] = TmdbDetails(SEED_TMDB, SEED_TITLE, SEED_YEAR, 96, "George A. Romero", None,
                                         poster_url=TMDB_POSTER)
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(Runner()),
        justwatch=jw or StubJustWatch(), roku=lambda: Roku("x", transport=fake.transport),
        tmdb=tmdb, sleep=lambda s: None,
    )
    hub.startup()
    return hub


def test_new_film_gets_tmdb_poster_without_opening_detail(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    fid = hub.resolve_ref(TMDB_REF)
    with hub.database.connect() as conn:
        assert library.get_film(conn, fid)["poster_url"] == TMDB_POSTER


def test_film_detail_replaces_justwatch_poster_with_tmdb(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    fid = seed_slug(hub)
    with hub.database.connect() as conn:
        library.set_film_poster(conn, fid, "https://images.justwatch.com/poster/1/s332/notld.jpg")
    assert hub.film_detail(TMDB_REF).film.poster_url == TMDB_POSTER
    with hub.database.connect() as conn:
        assert library.get_film(conn, fid)["poster_url"] == TMDB_POSTER


def test_search_shows_library_tmdb_poster_over_justwatch(tmp_path: Path) -> None:
    jw_poster = "https://images.justwatch.com/poster/1/s332/x.jpg"
    other = SearchHit("Other", 2000, jw_poster, 1, "tm2")
    jw = StubJustWatch(search_results=[SearchHit(SEED_TITLE, SEED_YEAR, jw_poster, SEED_TMDB, "tm1"), other])
    hub = tmdb_hub(tmp_path, jw)
    hub.resolve_ref(TMDB_REF)
    assert [h.poster_url for h in hub.search("night")] == [TMDB_POSTER, jw_poster]


def test_film_detail_uses_cache_and_stored_justwatch_id(env) -> None:
    hub, _, runner, _ = env
    calls_before = len(runner.calls)
    hub.film_detail(TMDB_REF)
    hub.film_detail(TMDB_REF)
    assert runner.calls[calls_before:] == []
    assert hub.justwatch.find_calls == [("Night of the Living Dead", 1968, 10331)]
    assert hub.justwatch.title_calls == ["tm1"]


def test_film_offer_cache_skips_justwatch_and_round_trips(env) -> None:
    hub, *_ = env
    hub.justwatch.film_details = JustWatchDetails(("Horror",), ("US",), 7.8, 140000, 7.5, 0.91)
    first = hub.film_detail(TMDB_REF)
    second = hub.film_detail(TMDB_REF)
    assert hub.justwatch.title_calls == ["tm1"]
    assert second.plans == first.plans
    assert second.where_to_watch == first.where_to_watch
    assert second.details == first.details
    assert second.details.genres == ["Horror"]


def test_offer_refresh_stores_the_watchlist_film_and_marks_the_run_ok(env) -> None:
    hub, *_ = env
    fid = seed_slug(hub)
    with hub.database.connect() as conn:
        watchlist = library.local_playlist_id(conn, "Watchlist")
    hub.add_to_playlist(watchlist, fid)
    run_id = hub.start_offer_refresh()
    assert run_id is not None
    hub.run_offer_refresh(run_id)
    with hub.database.connect() as conn:
        assert offers.fresh(conn, "tm1", "2026-12-16T20:00:00+00:00") is not None
        row = conn.execute("SELECT status, refreshed FROM offer_refresh WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "ok" and row["refreshed"] == 1
    assert hub.justwatch.find_calls == [("Night of the Living Dead", 1968, 10331)]


def test_offer_refresh_records_a_miss_and_skips_it_on_the_next_run(env) -> None:
    hub, *_ = env
    hub.justwatch = StubJustWatch(jw_id=None)
    fid = seed_slug(hub)
    with hub.database.connect() as conn:
        watchlist = library.local_playlist_id(conn, "Watchlist")
    hub.add_to_playlist(watchlist, fid)
    hub.run_offer_refresh(hub.start_offer_refresh())
    with hub.database.connect() as conn:
        assert conn.execute("SELECT count(*) FROM film_offer").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM offer_miss WHERE film_id = ?", (fid,)).fetchone()[0] == 1
    hub.run_offer_refresh(hub.start_offer_refresh())
    assert len(hub.justwatch.find_calls) == 1


def test_offer_refresh_records_a_miss_when_justwatch_id_conflicts(env) -> None:
    hub, *_ = env
    with hub.database.connect() as conn:
        watchlist = library.local_playlist_id(conn, library.WATCHLIST)
        identity.find_or_create(conn, title="Owner", year=1999, justwatch_id="tm1")
        fid = identity.find_or_create(conn, title="Contender", year=2000, letterboxd_slug="contender")
        library.add_playlist_entry(conn, watchlist, fid, hub.now())
    hub.run_offer_refresh(hub.start_offer_refresh())
    with hub.database.connect() as conn:
        assert conn.execute("SELECT count(*) FROM film_offer").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM offer_miss WHERE film_id = ?", (fid,)).fetchone()[0] == 1
    find_calls = list(hub.justwatch.find_calls)
    assert len(find_calls) == 1
    hub.run_offer_refresh(hub.start_offer_refresh())
    assert hub.justwatch.find_calls == find_calls


def test_offer_refresh_continues_after_one_film_fails(env) -> None:
    class RaisesForBad(StubJustWatch):
        def title(self, jw_id: str):
            if jw_id == "bad":
                raise JustWatchError("boom")
            return super().title(jw_id)

    hub, *_ = env
    hub.justwatch = RaisesForBad()
    with hub.database.connect() as conn:
        watchlist = library.local_playlist_id(conn, "Watchlist")
        bad = identity.find_or_create(conn, title="Bad", year=2000, justwatch_id="bad")
        good = identity.find_or_create(conn, title="Good", year=2001, justwatch_id="good")
        library.add_playlist_entry(conn, watchlist, bad, hub.now())
        library.add_playlist_entry(conn, watchlist, good, hub.now())
    run_id = hub.start_offer_refresh()
    hub.run_offer_refresh(run_id)
    with hub.database.connect() as conn:
        assert offers.fresh(conn, "bad", "2026-12-16T20:00:00+00:00") is None
        assert offers.fresh(conn, "good", "2026-12-16T20:00:00+00:00") is not None
        row = conn.execute("SELECT status, refreshed FROM offer_refresh WHERE id = ?", (run_id,)).fetchone()
    assert row["status"] == "ok" and row["refreshed"] == 1


def test_film_offer_cache_without_details_refetches_and_backfills(env) -> None:
    hub, *_ = env
    hub.justwatch.film_details = JustWatchDetails(("Horror",), ("US",), 7.8, 140000, 7.5, 0.91)
    with hub.database.connect() as conn:
        offers.store(conn, "tm1", [], "2026-12-16T20:00:00+00:00")
    detail = hub.film_detail(TMDB_REF)
    assert hub.justwatch.title_calls == ["tm1"]
    assert detail.details.genres == ["Horror"]
    assert detail.plans[0].service_id == "tubi"
    with hub.database.connect() as conn:
        assert offers.fresh(conn, "tm1", "2026-12-16T20:00:00+00:00").details is not None


ITUNES_RENT = RentalOffer("itunes", "Apple TV Store", "rent", "CA$ 6.99", ("HD", "4K"), True)
# No store link: the Apple TV app opens on its home.
ITUNES_RENT_SHOWN = RentalOfferSchema.model_validate(
    {**asdict(ITUNES_RENT), "tv": {"service_id": "appletv", "service_name": "Apple TV", "content_id": None}}
)


def test_film_offer_cache_round_trips_rentals(env) -> None:
    hub, *_ = env
    hub.justwatch.offer_list = []
    hub.justwatch.rentals = [ITUNES_RENT]
    first = hub.film_detail(TMDB_REF)
    second = hub.film_detail(TMDB_REF)
    assert hub.justwatch.title_calls == ["tm1"]
    assert second.rentals == first.rentals == [ITUNES_RENT_SHOWN]


def test_youtube_rental_matches_exact_title_from_youtube_movies_and_caches(env) -> None:
    hub, *_ = env
    hub.justwatch.offer_list = []
    hub.youtube = StubYouTube([
        YouTubeVideo("fanUpload", SEED_TITLE, "Some Channel", ""),
        YouTubeVideo("sequel", f"{SEED_TITLE} II", YOUTUBE_MOVIES_CHANNEL, ""),
        YouTubeVideo("store", SEED_TITLE.upper(), YOUTUBE_MOVIES_CHANNEL, ""),
    ])
    assert hub.film_detail(TMDB_REF).youtube_rental == "store"
    assert hub.film_detail(TMDB_REF).youtube_rental == "store"
    assert hub.youtube.queries == [(f"{SEED_TITLE} {SEED_YEAR}", "movie")]


def test_youtube_rental_caches_a_miss(env) -> None:
    hub, *_ = env
    hub.justwatch.offer_list = []
    hub.youtube = StubYouTube([])
    assert hub.film_detail(TMDB_REF).youtube_rental is None
    assert hub.film_detail(TMDB_REF).youtube_rental is None
    assert hub.youtube.calls == 1


def test_youtube_rental_skipped_when_a_service_plays_it_and_on_error(env) -> None:
    hub, *_ = env
    hub.youtube = StubYouTube([YouTubeVideo("store", SEED_TITLE, YOUTUBE_MOVIES_CHANNEL, "")])
    assert hub.film_detail(TMDB_REF).plans  # the stub offers Tubi
    assert hub.film_detail(TMDB_REF).youtube_rental is None
    assert hub.youtube.calls == 0
    hub.justwatch.offer_list = []
    expire_film_offers(hub)
    hub.youtube = StubYouTube(fail=True)
    assert hub.film_detail(TMDB_REF).youtube_rental is None
    with hub.database.connect() as conn:  # a failed search is not cached as a miss
        assert conn.execute("SELECT youtube_checked_at FROM film").fetchone()[0] is None


def test_film_offer_cache_without_rentals_refetches(env) -> None:
    hub, *_ = env
    hub.justwatch.offer_list = []
    hub.justwatch.rentals = [ITUNES_RENT]
    with hub.database.connect() as conn:  # a row cached before rentals were stored
        offers.store(conn, "tm1", [], "2026-12-16T20:00:00+00:00", details=JustWatchDetails())
    assert hub.film_detail(TMDB_REF).rentals == [ITUNES_RENT_SHOWN]
    assert hub.justwatch.title_calls == ["tm1"]


def test_film_offer_cache_fetches_missing_and_stale_rows(env) -> None:
    hub, *_ = env
    fid = seed_slug(hub)
    assert film_offer_row(hub) is None
    hub.film(fid)
    assert hub.justwatch.title_calls == ["tm1"]
    row = film_offer_row(hub)
    assert row["fetched_at"] == "2026-12-16T20:00:00+00:00"
    assert "tubitv" in row["offers"]
    with hub.database.connect() as conn:
        conn.execute("UPDATE film_offer SET fetched_at = '2000-01-01T00:00:00+00:00'")
    hub.film(fid)
    assert hub.justwatch.title_calls == ["tm1", "tm1"]
    assert film_offer_row(hub)["fetched_at"] == "2026-12-16T20:00:00+00:00"


def test_film_details_are_fetched_on_every_open(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    hub.tmdb.movies[SEED_TMDB] = replace(
        hub.tmdb.movies[SEED_TMDB], overview="The dead rise.", trailer_key="yt1",
        cast=((1, "Duane Jones"), (2, "Judith O'Dea"), (3, "Karl Hardman"), (4, "Marilyn Eastman")),
    )
    hub.justwatch.film_details = JustWatchDetails(("Horror",), ("US",), 7.8, 140000, 7.5, 0.91)
    fid = hub.resolve_ref(TMDB_REF)
    assert hub.film(fid).details.model_dump() == {
        "overview": "The dead rise.", "cast": ["Duane Jones", "Judith O'Dea", "Karl Hardman"],
        "trailer_key": "yt1", "french_title": None, "genres": ["Horror"], "countries": ["US"],
        "imdb_score": 7.8, "imdb_votes": 140000, "tmdb_score": 7.5, "jw_score": 0.91,
    }
    hub.justwatch.film_details = JustWatchDetails(genres=("Drama",))
    expire_film_offers(hub)
    assert hub.film(fid).details.genres == ["Drama"]
    assert hub.tmdb.calls == ["details", "details", "french_title", "details", "french_title"]


def test_film_without_tmdb_details_shows_empty_items(env) -> None:
    hub, *_ = env  # no TMDB key: details() fails, JustWatch has nothing
    detail = hub.film_detail(TMDB_REF)
    assert detail.details.model_dump() == {
        "overview": None, "cast": [], "trailer_key": None, "french_title": None,
        "genres": [], "countries": [],
        "imdb_score": None, "imdb_votes": None, "tmdb_score": None, "jw_score": None,
    }
    assert detail.my_entry is None


def test_film_shows_my_latest_diary_entry(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    # Two entries for one film: the older duplicate a pre-#307 app could have created.
    with hub.database.connect() as conn:
        diary_entry.insert(conn, fid, LogRequest(date(2025, 1, 2), rating=3.0, review="Old take"), "app")
        diary_entry.insert(conn, fid, LogRequest(date(2026, 5, 6), rating=4.5, liked=True, review="Better now"), "app")
    entry = hub.film(fid).my_entry
    assert (entry.watched_date, entry.rating, entry.liked, entry.review_text) == (
        "2026-05-06", 4.5, True, "Better now",
    )


def test_film_not_on_justwatch_has_no_plans(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(Runner()),
        justwatch=StubJustWatch(jw_id=None), roku=lambda: Roku("x", transport=fake.transport),
        sleep=lambda s: None,
    )
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert (detail.plans, detail.where_to_watch, detail.film.justwatch_id) == ([], [], None)
    assert detail.film.poster_url is None
    assert hub.justwatch.title_calls == []


def test_film_detail_rejects_bad_ref(env) -> None:
    hub, *_ = env
    with pytest.raises(ValueError):
        hub.film_detail("The Thing")


def test_play_deep_link_launches_and_creates_session(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "tubi", "deep_link"))
    assert launch.session_id is not None
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]
    assert sleeps == []
    s = hub.session(launch.session_id)
    assert (s.status, s.launch_check, s.plan, s.film_id) == ("playing", "pending", "deep_link", fid)


def test_play_open_has_no_keypress(env) -> None:
    hub, fake, *_ = env
    fid = film_id(hub)
    fake.calls.clear()
    hub.start(FilmTarget(fid, "tubi", "open"))
    assert fake.calls == [("POST", "/launch/41468")]


def test_play_appletv_opens_channel_without_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["appletv"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    hub.start(FilmTarget(fid, "appletv", "open"))
    assert fake.calls == [("POST", "/launch/551012")]


def test_play_disney_deep_link_repeats_select_while_player_stays_closed(tmp_path: Path) -> None:
    disney = StreamOffer(
        "disneyplus", "Disney Plus", "https://www.disneyplus.com/browse/entity-328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a"
    )
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db", ["disney"], letterboxd=Letterboxd(Runner()),
        justwatch=StubJustWatch(offers=[disney]), roku=lambda: Roku("x", transport=fake.transport),
        sleep=sleeps.append,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "disney", "deep_link"))
    launch.finish()
    launch_call = ("POST", "/launch/291097?contentId=328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a&mediaType=movie")
    rule = rule_for("disney")
    # The fake player never opens, so every attempt presses Select once more after its full watch window.
    assert [c for c in fake.calls if c[0] == "POST"] == [launch_call] + [("POST", "/keypress/Select")] * rule.post_launch_attempts
    assert sleeps[0] == rule.post_launch_settle_s
    assert len(sleeps) == 2 + rule.post_launch_attempts * round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)


def test_play_shudder_deep_link_launches_film_directly(tmp_path: Path) -> None:
    shudder = StreamOffer("shudder", "Shudder", "https://watch.shudder.com/interstitial/826433")
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["shudder"], letterboxd=Letterboxd(Runner()),
        justwatch=StubJustWatch(offers=[shudder]), roku=lambda: Roku("x", transport=fake.transport),
        sleep=lambda s: None,
    )
    hub.startup()
    fid = film_id(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p.service_id, p.kind, p.content_id) for p in detail.plans] == [
        ("shudder", "deep_link", "826433")
    ]
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "shudder", "deep_link"))
    assert launch.plan.kind == "deep_link"
    assert fake.calls == [("POST", "/launch/59997?contentId=826433&mediaType=movie")]
    s = hub.session(launch.session_id)
    assert (s.status, s.launch_check, s.plan, s.film_id) == ("playing", "pending", "deep_link", fid)


class StubPluto(Pluto):
    def __init__(self, ids: dict[str, str]) -> None:
        super().__init__()
        self.ids = ids
        self.lookups: list[str] = []

    def content_id(self, slug: str) -> str | None:
        if slug in self._ids:
            return self._ids[slug]
        self.lookups.append(slug)
        if (content_id := self.ids.get(slug)) is not None:
            self._ids[slug] = content_id
        return content_id


PLUTO_OFFER = StreamOffer("plutotv", "Pluto TV", "https://pluto.tv/on-demand/movies/gift-the-2015-1-1?utm_source=jw")


def test_play_pluto_deep_link_uses_looked_up_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["pluto"], letterboxd=Letterboxd(Runner()),
        justwatch=StubJustWatch(offers=[PLUTO_OFFER]), roku=lambda: Roku("x", transport=fake.transport),
        sleep=lambda s: None, pluto=StubPluto({"gift-the-2015-1-1": "645d0a1691275e001a8283d7"}),
    )
    hub.startup()
    fid = film_id(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p.service_id, p.kind, p.content_id) for p in detail.plans] == [
        ("pluto", "deep_link", "645d0a1691275e001a8283d7")
    ]
    fake.calls.clear()
    hub.start(FilmTarget(fid, "pluto", "deep_link"))
    assert fake.calls == [("POST", "/launch/252585?contentId=645d0a1691275e001a8283d7&mediaType=movie")]


def test_pluto_lookup_failure_falls_back_to_open(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["pluto"], letterboxd=Letterboxd(Runner()),
        justwatch=StubJustWatch(offers=[PLUTO_OFFER]), roku=lambda: Roku("x", transport=fake.transport),
        pluto=StubPluto({}),
    )
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p.service_id, p.kind) for p in detail.plans] == [("pluto", "open")]


def test_play_tv5_launches_without_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tv5"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    hub.start(FilmTarget(fid, "tv5", "open"))
    assert fake.calls == [("POST", "/launch/712085")]


def test_play_rejects_unknown_film_and_unplayable_service(env) -> None:
    hub, *_ = env
    with pytest.raises(NotFound):
        hub.start(FilmTarget(999, "tubi", "open"))
    with pytest.raises(Conflict):
        hub.start(FilmTarget(film_id(hub), "netflix", "open"))


def test_verify_launch_success_records_progress(env) -> None:
    hub, fake, _, sleeps = env
    launch = hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))
    fake.state, fake.position_ms, fake.duration_ms = "play", 5_000, 5_760_000
    assert launch.finish() is True
    assert sleeps[-1] == VERIFY_DELAY_S
    s = hub.session(launch.session_id)
    assert (s.launch_check, s.last_position_s, s.duration_s) == ("ok", 5, 5760)


def test_verify_launch_failure_when_tv_left_the_app(env) -> None:
    hub, fake, *_ = env
    launch = hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))
    fake.active = None
    assert launch.finish() is False
    assert hub.session(launch.session_id).launch_check == "failed"


def test_verify_launch_failure_when_tv_unreachable(env) -> None:
    hub, fake, *_ = env
    launch = hub.start(FilmTarget(film_id(hub), "tubi", "deep_link"))
    fake.down = True
    assert launch.finish() is False
    assert hub.session(launch.session_id).launch_check == "failed"


def test_close_session(env) -> None:
    hub, *_ = env
    assert hub.current_sessions().open is None
    session_id = start_session(hub, film_id(hub))
    assert hub.current_sessions().open.id == session_id
    assert hub.close(session_id, "unfinished").status == "unfinished"
    assert hub.current_sessions().open is None
    with pytest.raises(Conflict):
        hub.close(session_id, "not_watched")
    with pytest.raises(NotFound):
        hub.close(999, "not_watched")


def test_current_sessions_open_and_continue_watching(env) -> None:
    hub, *_ = env
    assert hub.current_sessions() == CurrentSessions(open=None, continue_watching=[])
    session_id = start_session(hub, film_id(hub))
    current = hub.current_sessions()
    assert current.continue_watching == []
    assert (current.open.id, current.open.year, current.open.channel_id) == (session_id, 1968, "41468")
    with hub.database.connect() as conn:
        runtime = library.get_film(conn, film_id(hub))["runtime"]
    assert "runtime" in current.open.model_dump()
    assert current.open.runtime == runtime
    hub.close(session_id, "unfinished")
    assert hub.current_sessions() == CurrentSessions(open=None, continue_watching=[hub.session(session_id)])


def test_current_sessions_open_carries_library_state(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    hub.start(FilmTarget(fid, "tubi", "open"))
    assert hub.current_sessions().open.library == SessionLibrary(my_entry=None, playlists=[])
    with hub.database.connect() as conn:
        diary_entry.insert(
            conn, fid, LogRequest(date(2026, 12, 1), rating=4.5, liked=True, review="Great"), "app"
        )
        library.add_playlist_entry(conn, library.local_playlist_id(conn, "Watchlist"), fid, hub.now())
    assert hub.current_sessions().open.library == SessionLibrary(
        my_entry=MyEntry(id=1, watched_date="2026-12-01", rating=4.5, liked=True, review_text="Great", tags=None),
        playlists=["Watchlist"],
    )


def test_closing_unfinished_keeps_only_two_continue_watching(env) -> None:
    hub, *_ = env
    with hub.database.connect() as conn:
        fids = [
            identity.find_or_create(conn, title=f"Film {i}", year=1980 + i, letterboxd_slug=f"film-{i}")
            for i in range(3)
        ]
    sessions = []
    for fid in fids:
        sid = start_session(hub, fid)
        hub.close(sid, "unfinished")
        sessions.append(sid)
    current = hub.current_sessions()
    # equal timestamps, so most-recent-first is highest id: sessions[2] then sessions[1]
    assert [s.id for s in current.continue_watching] == [sessions[2], sessions[1]]
    # the oldest film's unfinished session is deleted, not just hidden
    with pytest.raises(NotFound):
        hub.session(sessions[0])
    assert hub.session(sessions[1]).status == "unfinished"
    assert hub.session(sessions[2]).status == "unfinished"


def test_starting_a_film_leaves_the_playing_one_unfinished(env) -> None:
    hub, *_ = env
    with hub.database.connect() as conn:
        other = identity.find_or_create(conn, title="Other", year=1990, letterboxd_slug="other")
    first = start_session(hub, film_id(hub))
    second = start_session(hub, other)
    assert hub.session(first).status == "unfinished"
    assert hub.current_sessions().open.id == second
    hub.close(second, "not_watched")
    # the older session does not come back as the one playing
    assert hub.current_sessions().open is None
    assert [s.id for s in hub.current_sessions().continue_watching] == [first]


def test_attach_creates_open_session_and_closes_previous(env) -> None:
    hub, fake, *_ = env
    fid = film_id(hub)
    earlier = start_session(hub, fid)
    fake.calls.clear()
    session = hub.attach(fid, "13")  # Prime Video's channel
    assert (session.service_id, session.plan, session.launch_check, session.status) == (
        "prime", "open", "ok", "playing",
    )
    assert (session.manual, hub.session(earlier).manual) == (True, False)
    assert hub.session(earlier).status == "unfinished"
    assert hub.current_sessions().open.id == session.id
    assert fake.calls == []  # attaching never talks to the TV


def test_attach_rejects_unknown_film_and_links_known_channel(env) -> None:
    hub, *_ = env
    with pytest.raises(NotFound):
        hub.attach(999, "13")
    # Disney+ is known but not subscribed: it still links, unlike an untracked app.
    session = hub.attach(film_id(hub), "291097")
    assert (session.service_id, session.channel_id) == ("disney", "291097")
    # An app tvhub does not track stores only its channel, with no service.
    untracked = hub.attach(film_id(hub), "999999")
    assert (untracked.service_id, untracked.channel_id) == (None, "999999")


def test_record_progress(env) -> None:
    hub, *_ = env
    session_id = start_session(hub, film_id(hub))
    s = hub.record_progress(session_id, 600, 5400)
    assert (s.last_position_s, s.duration_s) == (600, 5400)
    with pytest.raises(NotFound):
        hub.record_progress(999, 1, 2)
    hub.close(session_id, "unfinished")
    with pytest.raises(Conflict):
        hub.record_progress(session_id, 1, 2)


def test_log_saves_to_diary_and_finishes_session(env) -> None:
    hub, _, runner, _ = env
    fid = film_id(hub)
    session_id = start_session(hub, fid)
    calls_before = len(runner.calls)
    result = hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=4.0, liked=True), session_id=session_id)
    assert result.lb_sync_state == "synced"
    assert set(result.model_dump()) == {"diary_entry_id", "lb_sync_state"}
    assert [args[0] for args in runner.calls[calls_before:]] == ["log"]
    assert hub.letterboxd_status().counts["synced"] == 1
    s = hub.session(session_id)
    assert (s.status, s.diary_entry_id) == ("finished", result.diary_entry_id)
    with hub.database.connect() as conn:
        seen = conn.execute("SELECT source FROM seen_film WHERE film_id = ?", (fid,)).fetchone()
    assert seen["source"] == "diary"
    with pytest.raises(Conflict):
        hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=session_id)


def test_log_closes_earlier_unfinished_sessions(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    # A film left unfinished, then played again and finished.
    earlier = start_session(hub, fid)
    hub.close(earlier, "unfinished")
    later = start_session(hub, fid)
    result = hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=later)
    assert hub.session(earlier).status == "finished"
    assert hub.session(earlier).diary_entry_id is None  # one entry, only on the logged session
    assert hub.session(later).diary_entry_id == result.diary_entry_id
    assert hub.current_sessions().continue_watching == []
    assert len(hub.diary().items) == 1


def test_log_finishes_earlier_session_of_the_same_film(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    other = start_session(hub, fid)
    target = start_session(hub, fid)  # leaves `other` unfinished
    hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=target)
    assert hub.session(other).status == "finished"
    assert hub.session(other).diary_entry_id is None


def test_log_film_rejects_a_session_of_another_film(env) -> None:
    hub, *_ = env
    session_id = start_session(hub, film_id(hub))
    with hub.database.connect() as conn:
        other = conn.execute("INSERT INTO film (title, fetched_at) VALUES ('Other', '2026-01-01')").lastrowid
    with pytest.raises(Conflict):
        hub.log_film(other, LogRequest(date(2026, 12, 16)), session_id=session_id)
    assert hub.session(session_id).status == "playing"


def test_log_film_repeat_key_returns_the_first_result(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    session_id = start_session(hub, fid)
    first = hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=session_id, key="k1")
    again = hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=session_id, key="k1")
    assert again == first
    assert len(hub.diary().items) == 1


def test_log_film_key_still_running_is_a_conflict(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    with hub.database.connect() as conn:
        idempotency.claim(conn, "k1", f"log film {fid}", hub.now())
    with pytest.raises(Conflict):
        hub.log_film(fid, LogRequest(date(2026, 12, 16)), key="k1")
    assert hub.diary().items == []


def test_log_film_reclaims_a_key_left_pending_by_a_dead_request(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    long_ago = (datetime.fromisoformat(hub.now()) - idempotency.STALE - timedelta(seconds=1)).isoformat()
    with hub.database.connect() as conn:
        idempotency.claim(conn, "k1", f"log film {fid}", long_ago)
    hub.log_film(fid, LogRequest(date(2026, 12, 16)), key="k1")
    assert len(hub.diary().items) == 1


def test_log_film_failure_frees_the_key_for_a_retry(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    session_id = start_session(hub, fid)
    hub.close(session_id, "not_watched")
    with pytest.raises(Conflict):
        hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=session_id, key="k1")
    hub.log_film(fid, LogRequest(date(2026, 12, 16)), key="k1")
    assert len(hub.diary().items) == 1


def test_log_film_edit_changes_only_the_rating(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    first = hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=4.5, review="Keep", liked=True, tags=("a",))).diary_entry_id
    base = LogRequest(date(2026, 12, 16), rating=4.5, review="Keep", liked=True, tags=("a",))
    again = hub.log_film(
        fid, LogRequest(date(2026, 12, 16), rating=4.0, review="Keep", liked=True, tags=("a",)),
        entry_choice="edit", entry_id=first, base=base,
    )
    assert again.diary_entry_id == first
    entry = hub.diary_entry(first)
    assert (entry.watched_date, entry.rating, entry.review_text, entry.liked, entry.tags) == (
        "2026-12-16", 4.0, "Keep", True, "a",
    )
    assert len(hub.diary().items) == 1


def test_log_film_rewatch_uses_today_and_keeps_untouched_fields(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    first = hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", liked=True, tags=("a",))).diary_entry_id
    base = LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", liked=True, tags=("a",))
    again = hub.log_film(
        fid, LogRequest(date(2026, 12, 16), rating=4.0, review="Keep", liked=True, tags=("a",)),
        entry_choice="rewatch", entry_id=first, base=base,
    )
    assert again.diary_entry_id == first
    entry = hub.diary_entry(first)
    assert (entry.watched_date, entry.rating, entry.review_text, entry.liked, entry.rewatch, entry.tags) == (
        "2026-12-16", 4.0, "Keep", True, True, "a",
    )
    assert len(hub.diary().items) == 1


def test_log_film_edit_keeps_the_rewatch_flag(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    first = hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=4.5, rewatch=True)).diary_entry_id
    base = LogRequest(date(2020, 1, 1), rating=4.5, rewatch=True)
    hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=3.0, rewatch=False), entry_choice="edit", entry_id=first, base=base)
    assert hub.diary_entry(first).rewatch is True


def test_log_film_without_a_choice_refuses_an_existing_entry(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=4.5))
    with pytest.raises(Conflict):
        hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=1.0))
    with pytest.raises(Conflict):
        hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=1.0, rewatch=True))
    assert len(hub.diary().items) == 1


def test_film_entry_returns_the_latest_entry(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    assert hub.film_entry(fid) is None
    hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=4.5, review="Keep", tags=("a", "b")))
    entry = hub.film_entry(fid)
    assert entry is not None
    assert (entry.id, entry.rating, entry.review_text, entry.tags) == (1, 4.5, "Keep", "a,b")


def test_answer_seen_skips_the_diary_when_already_logged(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    hub.log_film(fid, LogRequest(date(2020, 1, 1), rating=4.5))
    result = hub.answer_seen(SEED_TMDB, "seen", rating=3.0)
    assert result["diary_entry_id"] is None
    assert len(hub.diary().items) == 1


def test_log_film_repeat_key_returns_first_result_not_a_stale_refusal(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    first = hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=4.5), key="k1")
    stale_base = LogRequest(date(2026, 12, 16), rating=3.0)  # the entry changed since the form loaded
    again = hub.log_film(
        fid, LogRequest(date(2026, 12, 16), rating=4.5), key="k1",
        entry_choice="edit", entry_id=first.diary_entry_id, base=stale_base,
    )
    assert again == first
    assert len(hub.diary().items) == 1


def test_log_film_triggers_sync_inline_by_default(env) -> None:
    hub, _, _, _ = env
    hub.startup()
    hub.log_film(film_id(hub), LogRequest(date(2026, 12, 18)))
    assert hub.letterboxd_status().counts["synced"] == 1


def unposted_entry(hub: Hub, runner: Runner) -> int:
    """A diary entry whose post to Letterboxd failed, so the next sync posts it."""
    runner.fail_log = True
    entry_id = hub.log_film(film_id(hub), LogRequest(date(2026, 12, 18))).diary_entry_id
    runner.fail_log = False
    return entry_id


def test_edit_diary_returns_state_after_inline_sync(env) -> None:
    hub, _, runner, _ = env
    entry_id = unposted_entry(hub, runner)
    assert hub.edit_diary(entry_id, rating=2.5).lb_sync_state == "synced"


def test_edit_diary_drops_empty_stored_tags(env) -> None:
    hub, _, runner, _ = env
    entry_id = unposted_entry(hub, runner)
    with hub._db() as conn:
        conn.execute("UPDATE diary_entry SET tags = 'a,,b' WHERE id = ?", (entry_id,))
    assert hub.edit_diary(entry_id, rating=2.5).tags == "a,b"


def test_update_diary_returns_state_after_inline_sync(env) -> None:
    hub, _, runner, _ = env
    entry_id = unposted_entry(hub, runner)
    assert hub.update_diary(entry_id, LogRequest(date(2026, 12, 18), rating=2.5)).lb_sync_state == "synced"


def test_sync_letterboxd_reports_failures_then_posts(env) -> None:
    hub, _, runner, _ = env
    fid = film_id(hub)
    session_id = start_session(hub, fid)
    runner.fail_log = True
    hub.log_film(fid, LogRequest(date(2026, 12, 16), rating=3.5), session_id=session_id)
    report = hub.sync_letterboxd()
    assert report.synced == 0 and len(report.failed) == 1
    assert "session expired" in report.failed[0].error
    assert hub.letterboxd_status().counts["failed"] == 1
    runner.fail_log = False
    assert hub.sync_letterboxd() == SyncReport(synced=1, updated=0, deleted=0, failed=[], planned=[])
    assert hub.sync_letterboxd() == SyncReport(synced=0, updated=0, deleted=0, failed=[], planned=[])


def test_startup_does_not_raise_when_pending_post_fails(tmp_path: Path) -> None:
    runner = Runner()
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["tubi"], letterboxd=Letterboxd(runner), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=lambda s: None, letterboxd_sync=True,
    )
    hub.startup()
    fid = film_id(hub)
    session_id = start_session(hub, fid)
    runner.fail_log = True
    hub.log_film(fid, LogRequest(date(2026, 12, 16)), session_id=session_id)
    hub.startup()  # must log a warning, not raise
    assert hub.letterboxd_status().counts["failed"] == 1


def test_play_returns_before_prime_post_launch_steps(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleeps.append,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    assert launch.finish is not None
    assert fake.calls == [("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie")]
    assert sleeps == []
    assert hub.session(launch.session_id).launch_check == "pending"
    launch.finish()
    assert f"/keypress/{rule_for('prime').post_launch_key}" in [path for _, path in fake.calls]


def test_play_prime_presses_post_launch_key(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if seconds == POST_LAUNCH_PLAYER_POLL_S:
            fake.state = "play"

    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleep,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    rule = rule_for("prime")
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
        ("POST", f"/keypress/{rule.post_launch_key}"),
        ("GET", "/query/media-player"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
    ]
    assert sleeps == [rule.post_launch_settle_s, POST_LAUNCH_PLAYER_POLL_S, VERIFY_DELAY_S]


def test_play_prime_skips_key_when_player_already_playing(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.state = "play"
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    rule = rule_for("prime")
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
    ]
    assert sleeps == [rule.post_launch_settle_s, VERIFY_DELAY_S]


def test_play_prime_waits_for_channel_then_settles_before_key(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.active_on_launch = False
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            fake.active = ("13", "Prime Video")
        if len(sleeps) == 3:
            assert not any(path.startswith("/keypress/") for _, path in fake.calls)
        if len(sleeps) == 4:
            fake.state = "play"

    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleep,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    rule = rule_for("prime")
    assert sleeps == [0.5, 0.5, rule.post_launch_settle_s, POST_LAUNCH_PLAYER_POLL_S, VERIFY_DELAY_S]
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/active-app"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
        ("POST", "/keypress/Select"),
        ("GET", "/query/media-player"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
    ]


def test_play_prime_stops_pressing_key_once_player_opens(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if sleeps.count(POST_LAUNCH_PLAYER_POLL_S) == 3:
            fake.state = "play"

    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleep,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    rule = rule_for("prime")
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 1
    assert [path for _, path in fake.calls].count("/query/media-player") == 5
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * 3 + [VERIFY_DELAY_S]


def test_play_prime_presses_again_when_polls_stay_close(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    rule = rule_for("prime")
    polls_per_attempt = round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if sleeps.count(POST_LAUNCH_PLAYER_POLL_S) == polls_per_attempt + 3:
            fake.state = "play"

    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleep,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 2
    assert [path for _, path in fake.calls].count("/query/media-player") == polls_per_attempt + 5
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * (polls_per_attempt + 3) + [VERIFY_DELAY_S]


def test_play_prime_stops_pressing_key_at_max_attempts(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleeps.append,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
    launch.finish()
    rule = rule_for("prime")
    assert rule.post_launch_attempts == 3
    polls = round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 3
    assert [path for _, path in fake.calls].count("/query/media-player") == polls * 3 + 2
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * polls * 3 + [VERIFY_DELAY_S]


def test_one_post_launch_attempt_presses_key_once(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.state = "close"
    fake.calls.clear()
    sleeps: list[float] = []
    press_post_launch_key(
        Roku("x", transport=fake.transport), "Select", attempts=1, retry_s=0.0, sleep=sleeps.append,
    )
    assert fake.calls == [
        ("GET", "/query/media-player"),
        ("POST", "/keypress/Select"),
        ("GET", "/query/media-player"),
    ]
    assert sleeps == []


def test_transient_media_player_error_does_not_stop_retries(tmp_path: Path, caplog) -> None:
    fake = FakeRoku()
    fake.media_errors = 2  # one before the first press, one during the first retry/poll window
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleeps.append,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    with caplog.at_level("WARNING", logger="tvhub.core"):
        launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
        launch.finish()
    rule = rule_for("prime")
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == rule.post_launch_attempts
    warnings = [r for r in caplog.records if "media-player query failed" in r.getMessage()]
    assert len(warnings) == 2
    assert all("transient media-player failure" in r.getMessage() for r in warnings)
    assert rule_for("tubi").post_launch_attempts == 1


def test_play_prime_skips_key_when_channel_never_activates(tmp_path: Path, caplog) -> None:
    fake = FakeRoku()
    fake.active_on_launch = False
    sleeps: list[float] = []
    hub = build_hub(
        tmp_path / "t.db", ["tubi", "prime"], letterboxd=Letterboxd(Runner()), justwatch=StubJustWatch(),
        roku=lambda: Roku("x", transport=fake.transport), sleep=sleeps.append,
    )
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    with caplog.at_level("WARNING", logger="tvhub.core"):
        launch = hub.start(FilmTarget(fid, "prime", "deep_link"))
        launch.finish()
    assert not any(path.startswith("/keypress/") for _, path in fake.calls)
    assert [path for _, path in fake.calls].count("/query/active-app") == round(
        POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S
    ) + 2
    assert sleeps == [POST_LAUNCH_POLL_INTERVAL_S] * round(
        POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S
    ) + [VERIFY_DELAY_S]
    assert hub.session(launch.session_id).status == "playing"
    assert "skipping key Select" in caplog.text


def test_verify_launch_accepts_none_duration(env) -> None:
    hub, fake, _, sleeps = env
    launch = hub.start(FilmTarget(film_id(hub), "prime", "deep_link"))
    fake.state, fake.position_ms, fake.duration_ms = "play", 5_000, None
    assert launch.finish() is True
    assert sleeps[-1] == VERIFY_DELAY_S
    s = hub.session(launch.session_id)
    assert (s.launch_check, s.last_position_s, s.duration_s) == ("ok", 5, None)


def test_tv_status(env) -> None:
    hub, fake, *_ = env
    assert hub.tv_status() == "connected"
    fake.down = True
    assert hub.tv_status() == "unreachable"


def test_search_badge_matches_film_detail_order(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    jw = StubJustWatch(search_results=[hit])
    jw.search_paged = lambda q, first=30, after=None: (
        [(hit, tuple(jw.offer_list))], False, None
    )  # search returns the same offers as detail
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["crave", "prime", "tubi"], letterboxd=Letterboxd(Runner()), justwatch=jw,
        roku=lambda: Roku("x", transport=fake.transport),
    )
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    [badge] = [h.available for h in hub.search("night")]
    assert badge == ("Prime Video", "Tubi", "Crave")
    assert badge == tuple(p.service_name for p in detail.plans)


def test_search_lists_available_services_with_french_audio(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    jw = StubJustWatch(search_results=[hit])
    offers = (
        StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222", french_audio=True),
        StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/x-1"),
        StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1", french_audio=True),
    )
    jw.search_paged = lambda q, first=30, after=None: ([(hit, offers)], False, None)
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["crave", "tubi"], letterboxd=Letterboxd(Runner()), justwatch=jw,
        roku=lambda: Roku("x", transport=fake.transport),
    )
    hub.startup()
    [found] = hub.search("night")
    assert found.available == ("Tubi VF", "Crave")


def test_search_badge_lists_service_with_manual_link_but_no_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.database.path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'prime', 'x', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    hub.justwatch.search_paged = lambda q, first=30, after=None: ([(hit, ())], False, None)
    assert [h.available for h in hub.search("night")] == [(rule_for("prime").name,)]


def test_search_badge_treats_unresolved_pluto_offer_as_open_only(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    offers = (
        PLUTO_OFFER,
        StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
    )
    jw = StubJustWatch()
    jw.search_paged = lambda q, first=30, after=None: ([(hit, offers)], False, None)
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["pluto", "tubi"], letterboxd=Letterboxd(Runner()), justwatch=jw,
        roku=lambda: Roku("x", transport=fake.transport), pluto=StubPluto({}),
    )
    hub.startup()
    [badge] = [h.available for h in hub.search("night")]
    assert badge == ("Tubi", "Pluto TV")


def test_search_badge_matches_film_screen_for_unopened_pluto_film(tmp_path: Path) -> None:
    hit = SearchHit(SEED_TITLE, SEED_YEAR, None, SEED_TMDB, "tm1")
    offers = (StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"), PLUTO_OFFER)
    jw = StubJustWatch(offers=list(offers))
    jw.search_paged = lambda q, first=30, after=None: ([(hit, offers)], False, None)
    fake = FakeRoku()
    hub = build_hub(
        tmp_path / "t.db", ["pluto", "tubi"], letterboxd=Letterboxd(Runner()), justwatch=jw,
        roku=lambda: Roku("x", transport=fake.transport),
        pluto=StubPluto({"gift-the-2015-1-1": "645d0a1691275e001a8283d7"}),
    )
    hub.startup()
    [badge] = [h.available for h in hub.search("gift")]
    assert badge == ("Pluto TV", "Tubi")
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert tuple(p.service_name for p in detail.plans) == badge


def test_search_looks_up_each_pluto_slug_once(tmp_path: Path) -> None:
    hits = [
        (SearchHit(f"Film {i}", 2000 + i, None, 500 + i, f"tm{i}"),
         (StreamOffer("plutotv", "Pluto TV", f"https://pluto.tv/on-demand/movies/film-{i}"),))
        for i in range(3)
    ]
    jw = StubJustWatch()
    jw.search_paged = lambda q, first=30, after=None: (hits, False, None)
    fake = FakeRoku()
    pluto = StubPluto({f"film-{i}": f"{i:024x}" for i in range(3)})
    hub = build_hub(
        tmp_path / "t.db", ["pluto"], letterboxd=Letterboxd(Runner()), justwatch=jw,
        roku=lambda: Roku("x", transport=fake.transport), pluto=pluto,
    )
    hub.startup()
    hub.search("film")
    hub.search("film")
    assert sorted(pluto.lookups) == ["film-0", "film-1", "film-2"]


TMDB_BACKDROP = "https://image.tmdb.org/t/p/w780/notld-backdrop.jpg"


def with_backdrop(hub: Hub) -> None:
    hub.tmdb.movies[SEED_TMDB] = replace(hub.tmdb.movies[SEED_TMDB], backdrop_url=TMDB_BACKDROP)


def forget_backdrop(hub: Hub) -> None:
    with hub.database.connect() as conn:
        conn.execute("UPDATE film SET backdrop_url = NULL")


def test_film_details_store_backdrop(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    hub.tmdb.calls.clear()
    assert hub.current_sessions().open.backdrop_url == TMDB_BACKDROP
    assert hub.tmdb.calls == []


def test_current_sessions_fetches_missing_backdrop_once(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    forget_backdrop(hub)
    hub.tmdb.calls.clear()
    assert hub.current_sessions().open.backdrop_url == TMDB_BACKDROP
    assert hub.current_sessions().open.backdrop_url == TMDB_BACKDROP
    assert hub.tmdb.calls == ["details"]


def test_current_sessions_remembers_film_without_backdrop(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)  # the stub film has a poster and no backdrop
    hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    forget_backdrop(hub)
    hub.tmdb.calls.clear()
    assert hub.current_sessions().open.backdrop_url is None
    assert hub.current_sessions().open.backdrop_url is None
    assert hub.tmdb.calls == ["details"]


def test_current_sessions_retries_backdrop_after_tmdb_error(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    forget_backdrop(hub)
    hub.tmdb.fail = True
    assert hub.current_sessions().open.backdrop_url is None
    hub.tmdb.fail = False
    assert hub.current_sessions().open.backdrop_url == TMDB_BACKDROP


def test_current_sessions_remembers_film_unknown_to_tmdb(tmp_path: Path) -> None:
    hub = tmdb_hub(tmp_path)
    with_backdrop(hub)
    hub.start(FilmTarget(film_id(hub), "tubi", "open"))
    forget_backdrop(hub)
    del hub.tmdb.movies[SEED_TMDB]  # TMDB 404: not found
    hub.tmdb.calls.clear()
    assert hub.current_sessions().open.backdrop_url is None
    assert hub.current_sessions().open.backdrop_url is None
    assert hub.tmdb.calls == ["details"]

def test_playlist_entries_carry_available_services(env) -> None:
    hub, *_ = env
    now = hub.now()
    eight_days_before = "2026-12-08T20:00:00+00:00"
    with hub.database.connect() as conn:
        pid = library.local_playlist_id(conn, library.WATCHLIST)
        for key in ("A", "B", "C", "D"):
            fid = identity.find_or_create(
                conn, title=f"Film {key}", year=2000, tmdb_id=ord(key), letterboxd_slug=key.lower(),
                justwatch_id=f"jw{key}",
            )
            library.add_playlist_entry(conn, pid, fid, now)
        offers.store(
            conn, "jwA",
            [
                StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
                StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1"),
            ],
            now,
        )
        offers.store(
            conn, "jwB",
            [StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/2")],
            now,
        )
        offers.store(
            conn, "jwD",
            [StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/3")],
            eight_days_before,
        )
    page = hub.playlist(pid)
    assert {e.title: e.available for e in page.items} == {
        "Film A": [rule_for("tubi").name],
        "Film B": [],
        "Film C": None,
        "Film D": None,
    }
