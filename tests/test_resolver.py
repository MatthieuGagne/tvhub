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
    assert links_from_offers([NETFLIX, PRIME, TUBI]) == {"tubi": ("675222", "movie")}


def test_offer_without_id_is_offered_but_has_no_link() -> None:
    assert links_from_offers([TUBI_NO_ID]) == {}
    assert offered_services([TUBI_NO_ID, NETFLIX]) == {"tubi"}


def test_first_matching_offer_wins() -> None:
    second = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/111")
    assert links_from_offers([TUBI, second]) == {"tubi": ("675222", "movie")}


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
