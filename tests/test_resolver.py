from tvhub.models import StreamOffer
from tvhub.resolver import RULES, links_from_offers, offered_services, rule_for

TUBI = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/675222")
TUBI_NO_ID = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/")
PRIME = StreamOffer(
    "amazonprimevideo", "Amazon Prime Video",
    "https://app.primevideo.com/detail?gti=amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2",
)
NETFLIX = StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/81928701")


def test_tubi_rule() -> None:
    rule = rule_for("tubi")
    assert rule.channel_id == "41468"
    assert rule in RULES


def test_links_from_offers_extracts_tubi_id_and_ignores_unknown_services() -> None:
    assert links_from_offers([NETFLIX, PRIME, TUBI]) == {"tubi": ("675222", "movie"), "prime": (PRIME_GTI, "movie")}


def test_offer_without_id_is_offered_but_has_no_link() -> None:
    assert links_from_offers([TUBI_NO_ID]) == {}
    assert offered_services([TUBI_NO_ID, NETFLIX]) == {"tubi"}


def test_first_matching_offer_wins() -> None:
    second = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/111")
    assert links_from_offers([TUBI, second]) == {"tubi": ("675222", "movie")}


PRIME_GTI = "amzn1.dv.gti.20bc4553-b941-cf85-1b93-d39251f0cca2"
STARZ = StreamOffer(
    "amazonstarz", "Starz Amazon Channel",
    "https://app.primevideo.com/detail?gti=amzn1.dv.gti.e2a9f72d-7882-9049-4311-e74d8360643a",
)
PRIME_ADS = StreamOffer("amazonprimevideowithads", "Amazon Prime Video with Ads", PRIME.target_url)


def test_prime_offer_is_recognised_and_amazon_channels_are_not() -> None:
    assert offered_services([PRIME, STARZ]) == {"prime"}
    assert offered_services([PRIME_ADS]) == {"prime"}
    assert offered_services([STARZ]) == set()


def test_build_plans_orders_by_tier_then_priority() -> None:
    services = [svc("tubi", 0, "41468"), svc("prime", 1, "13")]
    links = [
        Link("tubi", "675222", "movie", "auto", False),
        Link("prime", PRIME_GTI, "movie", "auto", True),
    ]
    plans = build_plans(services, links, offered={"tubi", "prime"})
    # A verified link beats an unverified one even on a lower-priority service.
    assert [(p.service_id, p.kind) for p in plans] == [("prime", "deep_link"), ("tubi", "deep_link")]
    unverified = [Link("tubi", "675222", "movie", "auto", False), Link("prime", PRIME_GTI, "movie", "auto", False)]
    assert [p.service_id for p in build_plans(services, unverified, {"tubi", "prime"})] == ["tubi", "prime"]


def test_deep_link_plans_come_before_open_plans() -> None:
    services = [svc("prime", 0, "13"), svc("tubi", 1, "41468")]
    plans = build_plans(services, [Link("tubi", "675222", "movie", "auto", False)], offered={"tubi", "prime"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link"), ("prime", "open")]


def test_prime_link_from_gti() -> None:
    assert links_from_offers([PRIME])["prime"] == (PRIME_GTI, "movie")
    assert rule_for("prime").post_launch_key == "Select"


import pytest

from tvhub.models import Link, ServiceState, StreamOffer
from tvhub.resolver import RULES, best_link, build_plans, links_from_offers, offered_services, plan_for, rule_for


def svc(id: str, priority: int = 0, channel: str | None = "41468", subscribed: bool = True) -> ServiceState:
    return ServiceState(id=id, name=rule_for(id).name, channel_id=channel, subscribed=subscribed, priority=priority)


def test_best_link_prefers_manual_then_verified() -> None:
    auto = Link("tubi", "1", "movie", "auto", False)
    verified = Link("tubi", "2", "movie", "auto", True)
    manual = Link("tubi", "3", "movie", "manual", False)
    assert best_link([auto], "tubi") is auto
    assert best_link([auto, verified], "tubi") is verified
    assert best_link([verified, manual], "tubi") is manual
    assert best_link([auto], "prime") is None


def test_build_plans_deep_link() -> None:
    plans = build_plans([svc("tubi")], [Link("tubi", "675222", "movie", "auto", True)], offered={"tubi"})
    assert len(plans) == 1
    p = plans[0]
    assert (p.service_id, p.service_name, p.kind, p.channel_id) == ("tubi", "Tubi", "deep_link", "41468")
    assert (p.content_id, p.media_type, p.link_source, p.verified) == ("675222", "movie", "auto", True)
    assert p.post_launch_key == rule_for("tubi").post_launch_key


def test_build_plans_open_when_offered_without_link() -> None:
    plans = build_plans([svc("tubi")], [], offered={"tubi"})
    assert [(p.kind, p.content_id, p.post_launch_key) for p in plans] == [("open", None, None)]


def test_build_plans_skips_unsubscribed_unknown_channel_and_unoffered() -> None:
    link = [Link("tubi", "1", "movie", "auto", False)]
    assert build_plans([svc("tubi", subscribed=False)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi", channel=None)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi")], [], offered=set()) == []


def test_plan_for() -> None:
    tubi = svc("tubi")
    link = Link("tubi", "675222", "movie", "auto", False)
    assert plan_for(tubi, [link], "deep_link").content_id == "675222"
    assert plan_for(tubi, [], "open").kind == "open"
    with pytest.raises(ValueError):
        plan_for(tubi, [], "deep_link")


CRAVE = StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/oppenheimer-61743")


def test_crave_rule_discovers_channel() -> None:
    assert rule_for("crave").channel_id is None
    assert offered_services([CRAVE]) == {"crave"}
    assert links_from_offers([CRAVE]) == {}


DISNEY = StreamOffer(
    "disneyplus", "Disney Plus",
    "https://www.disneyplus.com/browse/entity-328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a",
)
DISNEY_PLAY = StreamOffer(
    "disneyplus", "Disney Plus", "https://www.disneyplus.com/play/f63db666-b097-4c61-99c1-b778de2d4ae1"
)
DISNEY_VIDEO = StreamOffer(
    "disneyplus", "Disney Plus", "https://www.disneyplus.com/video/f63db666-b097-4c61-99c1-b778de2d4ae1"
)
APPLE_TV = StreamOffer(
    "appletvplus", "Apple TV",
    "https://tv.apple.com/ca/movie/coda/umc.cmc.3eh9r5iz32ggdm4ccvw5igiir?at=1000l3V2",
)
APPLE_STORE = StreamOffer(
    "itunes", "Apple TV Store", "https://tv.apple.com/ca/movie/encanto/umc.cmc.3uji6fbqdcps9k4oxy1ikddrs"
)


def test_disney_rule_deep_links_and_profile_key() -> None:
    rule = rule_for("disney")
    assert (rule.channel_id, rule.app_name_re, rule.post_launch_key) == ("291097", r"^Disney Plus$", "Select")
    assert rule.post_launch_attempts == 1
    assert offered_services([DISNEY]) == {"disney"}
    uuid = "328b0ec7-6e50-4ead-aa7f-c8bb92e6f08a"
    assert links_from_offers([DISNEY]) == {"disney": (uuid, "movie")}
    assert links_from_offers([DISNEY_PLAY]) == {"disney": ("f63db666-b097-4c61-99c1-b778de2d4ae1", "movie")}
    assert links_from_offers([DISNEY_VIDEO]) == {"disney": ("f63db666-b097-4c61-99c1-b778de2d4ae1", "movie")}


def test_appletv_rule_is_open_only() -> None:
    rule = rule_for("appletv")
    assert (rule.channel_id, rule.app_name_re, rule.post_launch_key) == ("551012", r"^Apple TV$", None)
    assert offered_services([APPLE_TV]) == {"appletv"}
    assert links_from_offers([APPLE_TV]) == {}
    assert offered_services([APPLE_STORE]) == set()
    plans = build_plans([svc("appletv", 0, "551012")], [], offered={"appletv"})
    assert [(p.service_id, p.kind, p.content_id) for p in plans] == [("appletv", "open", None)]
