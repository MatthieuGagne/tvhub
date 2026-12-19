from datetime import date
from pathlib import Path

import pytest

from fake_roku import FakeRoku
from stub_justwatch import POSTER_URL, StubJustWatch
from tvhub import db, library
from tvhub.core import (
    POST_LAUNCH_CHANNEL_TIMEOUT_S,
    POST_LAUNCH_PLAYER_POLL_S,
    POST_LAUNCH_POLL_INTERVAL_S,
    VERIFY_DELAY_S,
    Conflict,
    Hub,
    NotFound,
    press_post_launch_key,
)
from tvhub.letterboxd import Letterboxd, LbdError
from tvhub.models import LogRequest, SearchHit, StreamOffer
from tvhub.resolver import rule_for
from tvhub.roku import Roku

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
    with hub._db() as conn:
        return library.find_or_create_film(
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
    hub = Hub(
        tmp_path / "t.db",
        Letterboxd(runner),
        StubJustWatch(),
        lambda: Roku("10.0.0.5", transport=fake.transport),
        ["tubi", "prime"],
        now=lambda: "2026-12-16T20:00:00+00:00",
        sleep=sleeps.append,
        letterboxd_sync=True,
    )
    hub.startup()
    seed_slug(hub)
    return hub, fake, runner, sleeps


def film_id(hub: Hub) -> int:
    seed_slug(hub)
    return hub.film_detail(TMDB_REF)["film"]["id"]


def test_startup_resolves_crave_channel_from_apps(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi", "crave"], sleep=lambda s: None)
    hub.startup()
    conn = db.connect(tmp_path / "t.db")
    assert library.get_service(conn, "crave").channel_id == "99999"
    conn.close()


def test_startup_survives_tv_down_and_crave_has_no_plan(tmp_path: Path) -> None:
    fake = FakeRoku()
    fake.down = True
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi", "crave"], sleep=lambda s: None)
    hub.startup()  # must not raise
    seed_slug(hub)
    services = [p["service_id"] for p in hub.film_detail(TMDB_REF)["plans"]]
    assert services == ["tubi"]  # Crave has no channel id yet, so no plan


def test_film_detail_returns_tubi_plan(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(TMDB_REF)
    assert detail["film"]["title"] == "Night of the Living Dead"
    assert [(p["service_id"], p["kind"], p["content_id"]) for p in detail["plans"]] == [
        ("tubi", "deep_link", "675222"), ("prime", "deep_link", PRIME_GTI)
    ]
    assert detail["where_to_watch"] == [
        {"service_name": "Tubi", "subscribed": True},
        {"service_name": "Prime Video", "subscribed": True},
        {"service_name": "Crave", "subscribed": False},
        {"service_name": "Netflix", "subscribed": False},
    ]
    assert (detail["film"]["tmdb_id"], detail["film"]["justwatch_id"]) == (10331, "tm1")


def test_film_detail_drops_stored_auto_link_when_offer_disappears(env) -> None:
    hub, *_ = env
    assert [p["service_id"] for p in hub.film_detail(TMDB_REF)["plans"]][:1] == ["tubi"]
    hub.justwatch.offer_list = [o for o in hub.justwatch.offer_list if o.service_id != "tubitv"]
    assert "tubi" not in [p["service_id"] for p in hub.film_detail(TMDB_REF)["plans"]]


def test_film_detail_keeps_manual_link_without_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.db_path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'tubi', '999', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hub.justwatch.offer_list = []
    plans = hub.film_detail(TMDB_REF)["plans"]
    assert [(p["service_id"], p["link_source"], p["content_id"]) for p in plans] == [("tubi", "manual", "999")]


def test_film_detail_stores_justwatch_poster(env) -> None:
    hub, *_ = env
    detail = hub.film_detail(TMDB_REF)
    assert detail["film"]["poster_url"] == POSTER_URL
    conn = db.connect(hub.db_path)
    try:
        row = library.get_film_by_tmdb(conn, SEED_TMDB)
    finally:
        conn.close()
    assert row["poster_url"] == POSTER_URL
    assert "letterboxd.com" not in row["poster_url"]


def test_film_detail_clears_poster_when_justwatch_has_none(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(poster_url=None),
              lambda: Roku("x", transport=fake.transport), ["tubi"], sleep=lambda s: None)
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert detail["film"]["poster_url"] is None
    conn = db.connect(hub.db_path)
    try:
        assert library.get_film_by_tmdb(conn, SEED_TMDB)["poster_url"] is None
    finally:
        conn.close()


def test_film_detail_replaces_legacy_letterboxd_poster_for_cached_match(env) -> None:
    hub, *_ = env
    fid = hub.film_detail(TMDB_REF)["film"]["id"]
    conn = db.connect(hub.db_path)
    try:
        with conn:
            library.set_film_poster(conn, fid, "https://letterboxd.com/film/night-of-the-living-dead/image-230/")
    finally:
        conn.close()
    detail = hub.film_detail(TMDB_REF)
    assert (detail["film"]["justwatch_id"], detail["film"]["poster_url"]) == ("tm1", POSTER_URL)
    conn = db.connect(hub.db_path)
    try:
        row = library.get_film(conn, fid)
    finally:
        conn.close()
    assert (row["justwatch_id"], row["poster_url"]) == ("tm1", POSTER_URL)
    assert len(hub.justwatch.find_calls) == 2


def test_film_detail_refetches_missing_poster_for_justwatch_match(env) -> None:
    hub, *_ = env
    fid = seed_slug(hub)
    with hub._db() as conn:
        library.set_justwatch_match(conn, fid, "tm1", None)
        conn.execute("UPDATE film SET fetched_at = ? WHERE id = ?", (hub.now(), fid))  # fresh row
    hub.justwatch.jw_id = "tm999"
    detail = hub.film_detail(TMDB_REF)
    assert (detail["film"]["justwatch_id"], detail["film"]["poster_url"]) == ("tm1", POSTER_URL)
    assert hub.justwatch.find_calls == [(SEED_TITLE, SEED_YEAR, SEED_TMDB)]
    with hub._db() as conn:
        row = library.get_film(conn, fid)
    assert (row["justwatch_id"], row["poster_url"]) == ("tm1", POSTER_URL)


def test_film_detail_uses_cache_and_stored_justwatch_id(env) -> None:
    hub, _, runner, _ = env
    hub.film_detail(TMDB_REF)
    hub.film_detail(TMDB_REF)
    assert runner.calls == []
    assert hub.justwatch.find_calls == [("Night of the Living Dead", 1968, 10331)]
    assert hub.justwatch.offer_calls == ["tm1", "tm1"]


def test_film_not_on_justwatch_has_no_plans(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(jw_id=None),
              lambda: Roku("x", transport=fake.transport), ["tubi"], sleep=lambda s: None)
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert (detail["plans"], detail["where_to_watch"], detail["film"]["justwatch_id"]) == ([], [], None)
    assert detail["film"]["poster_url"] is None
    assert hub.justwatch.offer_calls == []


def test_film_detail_rejects_bad_ref(env) -> None:
    hub, *_ = env
    with pytest.raises(ValueError):
        hub.film_detail("The Thing")


def test_play_deep_link_launches_and_creates_session(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.calls.clear()
    session_id, plan = hub.play(fid, "tubi", "deep_link")
    assert fake.calls == [("POST", "/launch/41468?contentId=675222&mediaType=movie")]
    assert sleeps == []
    s = hub.session(session_id)
    assert (s["status"], s["launch_check"], s["plan"], s["film_id"]) == ("playing", "pending", "deep_link", fid)


def test_play_open_has_no_keypress(env) -> None:
    hub, fake, *_ = env
    fid = film_id(hub)
    fake.calls.clear()
    hub.play(fid, "tubi", "open")
    assert fake.calls == [("POST", "/launch/41468")]


def test_play_appletv_opens_channel_without_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["appletv"], sleep=lambda s: None)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    hub.play(fid, "appletv", "open")
    assert fake.calls == [("POST", "/launch/551012")]


def test_play_disney_deep_link_repeats_select_while_player_stays_closed(tmp_path: Path) -> None:
    disney = StreamOffer(
        "disneyplus", "Disney Plus", "https://www.disneyplus.com/browse/entity-328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a"
    )
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(offers=[disney]),
              lambda: Roku("x", transport=fake.transport), ["disney"], sleep=sleeps.append)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "disney", "deep_link")
    hub.post_launch(plan)
    launch = ("POST", "/launch/291097?contentId=328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a&mediaType=movie")
    rule = rule_for("disney")
    # The fake player never opens, so every attempt presses Select once more after its full watch window.
    assert [c for c in fake.calls if c[0] == "POST"] == [launch] + [("POST", "/keypress/Select")] * rule.post_launch_attempts
    assert sleeps[0] == rule.post_launch_settle_s
    assert len(sleeps) == 1 + rule.post_launch_attempts * round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)


def test_play_shudder_deep_link_launches_film_directly(tmp_path: Path) -> None:
    shudder = StreamOffer("shudder", "Shudder", "https://watch.shudder.com/interstitial/826433")
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(offers=[shudder]),
              lambda: Roku("x", transport=fake.transport), ["shudder"], sleep=lambda s: None)
    hub.startup()
    fid = film_id(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p["service_id"], p["kind"], p["content_id"]) for p in detail["plans"]] == [
        ("shudder", "deep_link", "826433")
    ]
    fake.calls.clear()
    session_id, plan = hub.play(fid, "shudder", "deep_link")
    assert plan.kind == "deep_link"
    assert fake.calls == [("POST", "/launch/59997?contentId=826433&mediaType=movie")]
    s = hub.session(session_id)
    assert (s["status"], s["launch_check"], s["plan"], s["film_id"]) == ("playing", "pending", "deep_link", fid)


class StubPluto:
    def __init__(self, ids: dict[str, str]) -> None:
        self.ids = ids

    def content_id(self, slug: str) -> str | None:
        return self.ids.get(slug)


PLUTO_OFFER = StreamOffer("plutotv", "Pluto TV", "https://pluto.tv/on-demand/movies/gift-the-2015-1-1?utm_source=jw")


def test_play_pluto_deep_link_uses_looked_up_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(offers=[PLUTO_OFFER]),
              lambda: Roku("x", transport=fake.transport), ["pluto"], sleep=lambda s: None,
              pluto=StubPluto({"gift-the-2015-1-1": "645d0a1691275e001a8283d7"}))
    hub.startup()
    fid = film_id(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p["service_id"], p["kind"], p["content_id"]) for p in detail["plans"]] == [
        ("pluto", "deep_link", "645d0a1691275e001a8283d7")
    ]
    fake.calls.clear()
    hub.play(fid, "pluto", "deep_link")
    assert fake.calls == [("POST", "/launch/252585?contentId=645d0a1691275e001a8283d7&mediaType=movie")]


def test_pluto_lookup_failure_falls_back_to_open(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(offers=[PLUTO_OFFER]),
              lambda: Roku("x", transport=fake.transport), ["pluto"], pluto=StubPluto({}))
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    assert [(p["service_id"], p["kind"]) for p in detail["plans"]] == [("pluto", "open")]


def test_play_tv5_launches_without_content_id(tmp_path: Path) -> None:
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tv5"], sleep=lambda s: None)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    hub.play(fid, "tv5", "open")
    assert fake.calls == [("POST", "/launch/712085")]


def test_play_rejects_unknown_film_and_unplayable_service(env) -> None:
    hub, *_ = env
    with pytest.raises(NotFound):
        hub.play(999, "tubi", "open")
    with pytest.raises(Conflict):
        hub.play(film_id(hub), "netflix", "open")


def test_verify_launch_success_records_progress_and_verifies_link(env) -> None:
    hub, fake, _, sleeps = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.state, fake.position_ms, fake.duration_ms = "play", 5_000, 5_760_000
    assert hub.verify_launch(session_id, plan) is True
    assert sleeps[-1] == VERIFY_DELAY_S
    s = hub.session(session_id)
    assert (s["launch_check"], s["last_position_s"], s["duration_s"]) == ("ok", 5, 5760)
    assert hub.film_detail(TMDB_REF)["plans"][0]["verified"] is True


def test_verify_launch_failure_when_tv_left_the_app(env) -> None:
    hub, fake, *_ = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.active = None
    assert hub.verify_launch(session_id, plan) is False
    assert hub.session(session_id)["launch_check"] == "failed"


def test_verify_launch_failure_when_tv_unreachable(env) -> None:
    hub, fake, *_ = env
    session_id, plan = hub.play(film_id(hub), "tubi", "deep_link")
    fake.down = True
    assert hub.verify_launch(session_id, plan) is False
    assert hub.session(session_id)["launch_check"] == "failed"


def test_prompt_and_close(env) -> None:
    hub, *_ = env
    assert hub.prompt() is None
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    assert hub.prompt()["id"] == session_id
    assert hub.close(session_id, "unfinished")["status"] == "unfinished"
    assert hub.prompt() is None
    with pytest.raises(Conflict):
        hub.close(session_id, "not_watched")
    with pytest.raises(NotFound):
        hub.close(999, "not_watched")


def test_log_saves_to_diary_and_finishes_session(env) -> None:
    hub, _, runner, _ = env
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    calls_before = len(runner.calls)
    result = hub.log(session_id, LogRequest(date(2026, 12, 16), rating=4.0, liked=True))
    assert result["lb_sync_state"] == "pending"
    assert set(result) == {"diary_entry_id", "lb_sync_state"}
    assert runner.calls[calls_before:] == []
    assert hub.letterboxd_status()["counts"]["pending"] == 1
    s = hub.session(session_id)
    assert (s["status"], s["diary_entry_id"]) == ("finished", result["diary_entry_id"])
    with pytest.raises(Conflict):
        hub.log(session_id, LogRequest(date(2026, 12, 16)))


def test_sync_letterboxd_reports_failures_then_posts(env) -> None:
    hub, _, runner, _ = env
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    runner.fail_log = True
    hub.log(session_id, LogRequest(date(2026, 12, 16), rating=3.5))
    report = hub.sync_letterboxd()
    assert report["synced"] == 0 and len(report["failed"]) == 1
    assert "session expired" in report["failed"][0]["error"]
    assert hub.letterboxd_status()["counts"]["failed"] == 1
    runner.fail_log = False
    assert hub.sync_letterboxd() == {"synced": 1, "failed": []}
    assert hub.sync_letterboxd() == {"synced": 0, "failed": []}


def test_startup_does_not_raise_when_pending_post_fails(tmp_path: Path) -> None:
    runner = Runner()
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(runner), StubJustWatch(), lambda: Roku("x", transport=fake.transport),
              ["tubi"], sleep=lambda s: None, letterboxd_sync=True)
    hub.startup()
    session_id, _ = hub.play(film_id(hub), "tubi", "open")
    runner.fail_log = True
    hub.log(session_id, LogRequest(date(2026, 12, 16)))
    hub.startup()  # must log a warning, not raise
    assert hub.letterboxd_status()["counts"]["failed"] == 1


def test_play_returns_before_prime_post_launch_steps(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleeps.append)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    session_id, plan = hub.play(fid, "prime", "deep_link")
    assert fake.calls == [("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie")]
    assert sleeps == []
    assert hub.session(session_id)["launch_check"] == "pending"
    hub.post_launch(plan)
    assert f"/keypress/{rule_for('prime').post_launch_key}" in [path for _, path in fake.calls]


def test_play_prime_presses_post_launch_key(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if seconds == POST_LAUNCH_PLAYER_POLL_S:
            fake.state = "play"

    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleep)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    rule = rule_for("prime")
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
        ("POST", f"/keypress/{rule.post_launch_key}"),
        ("GET", "/query/media-player"),
    ]
    assert sleeps == [rule.post_launch_settle_s, POST_LAUNCH_PLAYER_POLL_S]


def test_play_prime_skips_key_when_player_already_playing(env) -> None:
    hub, fake, _, sleeps = env
    fid = film_id(hub)
    fake.state = "play"
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    rule = rule_for("prime")
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
    ]
    assert sleeps == [rule.post_launch_settle_s]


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

    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleep)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    rule = rule_for("prime")
    assert sleeps == [0.5, 0.5, rule.post_launch_settle_s, POST_LAUNCH_PLAYER_POLL_S]
    assert fake.calls == [
        ("POST", f"/launch/13?contentId={PRIME_GTI}&mediaType=movie"),
        ("GET", "/query/active-app"),
        ("GET", "/query/active-app"),
        ("GET", "/query/active-app"),
        ("GET", "/query/media-player"),
        ("POST", "/keypress/Select"),
        ("GET", "/query/media-player"),
    ]


def test_play_prime_stops_pressing_key_once_player_opens(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if sleeps.count(POST_LAUNCH_PLAYER_POLL_S) == 3:
            fake.state = "play"

    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleep)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    rule = rule_for("prime")
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 1
    assert [path for _, path in fake.calls].count("/query/media-player") == 4
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * 3


def test_play_prime_presses_again_when_polls_stay_close(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    rule = rule_for("prime")
    polls_per_attempt = round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if sleeps.count(POST_LAUNCH_PLAYER_POLL_S) == polls_per_attempt + 3:
            fake.state = "play"

    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleep)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 2
    assert [path for _, path in fake.calls].count("/query/media-player") == polls_per_attempt + 4
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * (polls_per_attempt + 3)


def test_play_prime_stops_pressing_key_at_max_attempts(tmp_path: Path) -> None:
    fake = FakeRoku()
    sleeps: list[float] = []
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleeps.append)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    _, plan = hub.play(fid, "prime", "deep_link")
    hub.post_launch(plan)
    rule = rule_for("prime")
    assert rule.post_launch_attempts == 3
    polls = round(rule.post_launch_retry_s / POST_LAUNCH_PLAYER_POLL_S)
    assert [path for _, path in fake.calls].count(f"/keypress/{rule.post_launch_key}") == 3
    assert [path for _, path in fake.calls].count("/query/media-player") == polls * 3 + 1
    assert sleeps == [rule.post_launch_settle_s] + [POST_LAUNCH_PLAYER_POLL_S] * polls * 3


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
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleeps.append)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    with caplog.at_level("WARNING", logger="tvhub.core"):
        _, plan = hub.play(fid, "prime", "deep_link")
        hub.post_launch(plan)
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
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), StubJustWatch(),
              lambda: Roku("x", transport=fake.transport), ["tubi", "prime"], sleep=sleeps.append)
    hub.startup()
    fid = film_id(hub)
    fake.calls.clear()
    with caplog.at_level("WARNING", logger="tvhub.core"):
        session_id, plan = hub.play(fid, "prime", "deep_link")
        hub.post_launch(plan)
    assert not any(path.startswith("/keypress/") for _, path in fake.calls)
    assert [path for _, path in fake.calls].count("/query/active-app") == round(
        POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S
    ) + 1
    assert sleeps == [POST_LAUNCH_POLL_INTERVAL_S] * round(
        POST_LAUNCH_CHANNEL_TIMEOUT_S / POST_LAUNCH_POLL_INTERVAL_S
    )
    assert hub.session(session_id)["status"] == "playing"
    assert "skipping key Select" in caplog.text


def test_verify_launch_accepts_none_duration(env) -> None:
    hub, fake, _, sleeps = env
    session_id, plan = hub.play(film_id(hub), "prime", "deep_link")
    fake.state, fake.position_ms, fake.duration_ms = "play", 5_000, None
    assert hub.verify_launch(session_id, plan) is True
    s = hub.session(session_id)
    assert (s["launch_check"], s["last_position_s"], s["duration_s"]) == ("ok", 5, None)


def test_tv_status(env) -> None:
    hub, fake, *_ = env
    assert hub.tv_status() == "connected"
    fake.down = True
    assert hub.tv_status() == "unreachable"


def test_search_badge_matches_film_detail_order(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    jw = StubJustWatch(search_results=[hit])
    jw.search = lambda q: [(hit, tuple(jw.offer_list))]  # search returns the same offers as detail
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), jw,
              lambda: Roku("x", transport=fake.transport), ["crave", "prime", "tubi"])
    hub.startup()
    seed_slug(hub)
    detail = hub.film_detail(TMDB_REF)
    [badge] = [h.available for h in hub.search("night")]
    assert badge == ("Prime Video", "Tubi", "Crave")
    assert badge == tuple(p["service_name"] for p in detail["plans"])


def test_search_badge_lists_service_with_manual_link_but_no_offer(env) -> None:
    hub, *_ = env
    fid = film_id(hub)
    conn = db.connect(hub.db_path)
    conn.execute(
        "INSERT INTO content_link (film_id, service_id, content_id, media_type, source) "
        "VALUES (?, 'prime', 'x', 'movie', 'manual')", (fid,))
    conn.commit()
    conn.close()
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    hub.justwatch.search = lambda q: [(hit, ())]
    assert [h.available for h in hub.search("night")] == [(rule_for("prime").name,)]


def test_search_badge_treats_unresolved_pluto_offer_as_open_only(tmp_path: Path) -> None:
    hit = SearchHit("Night of the Living Dead", 1968, None, 10331, "tm1")
    offers = (
        PLUTO_OFFER,
        StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/1"),
    )
    jw = StubJustWatch()
    jw.search = lambda q: [(hit, offers)]
    fake = FakeRoku()
    hub = Hub(tmp_path / "t.db", Letterboxd(Runner()), jw,
              lambda: Roku("x", transport=fake.transport), ["pluto", "tubi"], pluto=StubPluto({}))
    hub.startup()
    [badge] = [h.available for h in hub.search("night")]
    assert badge == ("Tubi", "Pluto TV")
