from tvhub.models import Link, RentalApp, RentalKind, RentalOffer, StreamOffer, WatchOption
from tvhub.resolver import (
    RULES,
    build_plans,
    links_from_offers,
    offer_target_urls,
    offered_services,
    rank_rentals,
    rank_services,
    rental_app,
    rental_plan,
    rule_for,
    where_to_watch,
)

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


def test_offer_target_urls_returns_url_for_every_service_with_a_link() -> None:
    crave = StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/inland-empire")
    appletv = StreamOffer("appletvplus", "Apple TV", "https://tv.apple.com/us/movie/x")
    nfb = StreamOffer("nfb", "NFB/ONF", "https://www.nfb.ca/film/foo/")
    assert offer_target_urls([TUBI, crave, appletv, nfb]) == {
        "tubi": "https://tubitv.com/movies/675222",
        "crave": "https://www.crave.ca/en/movie/inland-empire",
        "appletv": "https://tv.apple.com/us/movie/x",
        "nfb": "https://www.nfb.ca/film/foo/",
    }


def test_offer_target_urls_first_offer_wins() -> None:
    first = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/111")
    second = StreamOffer("tubitv", "Tubi TV", "https://tubitv.com/movies/222")
    assert offer_target_urls([first, second]) == {"tubi": "https://tubitv.com/movies/111"}


def test_offer_target_urls_skips_resold_channels_with_a_reseller_url() -> None:
    crave_channel = StreamOffer("amazoncrave", "Crave Amazon Channel", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.x")
    assert offer_target_urls([crave_channel]) == {}  # resold channel opens Prime, not the Crave app


def test_offer_target_urls_keeps_a_resold_channel_with_the_services_own_url() -> None:
    # Shudder's Amazon/Apple TV channels carry Shudder's own watch.shudder.com URL, so they deep link too.
    shudder_amazon = StreamOffer("amazonshudder", "Shudder Amazon Channel", "https://watch.shudder.com/interstitial/826433")
    assert offer_target_urls([shudder_amazon]) == {"shudder": "https://watch.shudder.com/interstitial/826433"}
    shudder_amazon_prime = StreamOffer("amazonshudder", "Shudder Amazon Channel", "https://app.primevideo.com/detail?gti=x")
    assert offer_target_urls([shudder_amazon_prime]) == {}


def test_offer_target_urls_own_service_wins_over_resold_channel() -> None:
    crave_channel = StreamOffer("amazoncrave", "Crave Amazon Channel", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.x")
    crave_own = StreamOffer("crave", "Crave", "https://www.crave.ca/en/movie/inland-empire")
    assert offer_target_urls([crave_channel, crave_own]) == {"crave": "https://www.crave.ca/en/movie/inland-empire"}


def test_links_from_offers_extracts_tubi_id_and_ignores_unknown_services() -> None:
    assert links_from_offers([NETFLIX, PRIME, TUBI]) == {"tubi": ("675222", "movie"), "prime": (PRIME_GTI, "movie")}


def test_where_to_watch_puts_subscribed_first_in_your_order_then_others_once() -> None:
    prime_ads = StreamOffer("amazonprimevideowithads", "Amazon Prime Video with Ads", PRIME.target_url)
    netflix_4k = StreamOffer("netflix", "Netflix", "https://www.netflix.com/title/1")
    offers = [NETFLIX, PRIME, prime_ads, netflix_4k, TUBI]
    # TOU.TV is not a JustWatch offer; it comes in through `offered` from the catalog match.
    assert where_to_watch(offers, offered_services(offers) | {"toutv"}, ["toutv", "tubi"]) == [
        WatchOption("ICI TOU.TV", True),
        WatchOption("Tubi", True),
        WatchOption("Netflix", False),
        WatchOption("Prime Video", False),
    ]


def test_where_to_watch_merges_channel_and_tier_variants_and_hides_justwatch() -> None:
    def offer(tech: str, name: str) -> StreamOffer:
        return StreamOffer(tech, name, f"https://example.com/{tech}")

    offers = [
        offer("amazoncrave", "Crave Amazon Channel"),
        offer("crave", "Crave"),
        offer("netflixbasicwithads", "Netflix Standard with Ads"),
        offer("netflix", "Netflix"),
        offer("netflixkids", "Netflix Kids"),
        offer("amazonparamountplus", "Paramount+ Amazon Channel"),
        offer("paramountpluspremium", "Paramount Plus Premium"),
        offer("appletvshudder", "Shudder Apple TV channel"),
        offer("amazonstarz", "Starz Amazon Channel"),
        offer("justwatchtv", "JustWatch TV Free"),
        offer("justwatchtvplus", "JustWatch TV Plus"),
    ]
    assert where_to_watch(offers, offered_services(offers), ["crave"]) == [
        WatchOption("Crave", True),
        WatchOption("Netflix", False),
        WatchOption("Paramount+", False),
        WatchOption("Shudder", False),
        WatchOption("Starz", False),
    ]


def test_where_to_watch_is_vf_when_any_variant_of_the_service_has_french_audio() -> None:
    def offer(tech: str, name: str, french: bool) -> StreamOffer:
        return StreamOffer(tech, name, f"https://example.com/{tech}", french_audio=french)

    offers = [
        offer("crave", "Crave", False),
        offer("amazoncrave", "Crave Amazon Channel", True),
        offer("netflixbasicwithads", "Netflix Standard with Ads", True),
        offer("netflix", "Netflix", False),
        offer("mubi", "MUBI", False),
    ]
    assert where_to_watch(offers, offered_services(offers), ["crave"]) == [
        WatchOption("Crave", True, vf=True),
        WatchOption("Netflix", False, vf=True),
        WatchOption("MUBI", False),
    ]


def test_crave_amazon_channel_alone_counts_as_crave() -> None:
    channel = StreamOffer("amazoncrave", "Crave Amazon Channel", "https://app.primevideo.com/detail?gti=amzn1.dv.gti.x")
    assert offered_services([channel]) == {"crave"}
    assert where_to_watch([channel], offered_services([channel]), ["crave"]) == [WatchOption("Crave", True)]
    assert links_from_offers([channel]) == {}  # open-channel only, never a Prime deep link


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


def test_open_only_top_service_loses_to_lower_deep_link() -> None:
    services = [svc("crave", 0, "1"), svc("tubi", 1, "41468")]
    links = [Link("tubi", "675222", "movie", "auto")]
    plans = build_plans(services, links, offered={"crave", "tubi"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link"), ("crave", "open")]


def test_stale_auto_link_is_not_offered() -> None:
    # JustWatch no longer lists Tubi for this film; the stored auto link must not be offered.
    links = [Link("tubi", "675222", "movie", "auto")]
    assert build_plans([svc("tubi", 0, "41468")], links, offered=set()) == []


def test_stored_auto_link_kept_while_service_still_offered() -> None:
    links = [Link("tubi", "675222", "movie", "auto")]
    plans = build_plans([svc("tubi", 0, "41468")], links, offered={"tubi"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link")]


def test_manual_link_offered_without_justwatch_offer() -> None:
    links = [Link("crave", "61743", "movie", "manual")]
    plans = build_plans([svc("tubi", 0, "41468"), svc("crave", 1, "1")], links, offered=set())
    assert [(p.service_id, p.kind, p.link_source) for p in plans] == [("crave", "deep_link", "manual")]


def test_stale_auto_link_does_not_shadow_manual_link() -> None:
    links = [Link("crave", "1", "movie", "auto"), Link("crave", "2", "movie", "manual")]
    assert rank_services(["crave"], links, offered=set()) == [("crave", links[1])]


def test_rank_services_direct_class_then_list_order() -> None:
    links = [
        Link("prime", "p", "movie", "auto"),
        Link("tubi", "t", "movie", "auto"),
        Link("plex", "x", "movie", "manual"),  # pasted
    ]
    order = ["crave", "prime", "tubi", "plex", "shudder"]
    offered = {"crave", "prime", "tubi", "shudder"}
    # Link kind does not reorder services: direct ones in list order, then open-only in list order.
    assert [s for s, _ in rank_services(order, links, offered)] == ["prime", "tubi", "plex", "crave", "shudder"]


def test_service_priority_orders_direct_services() -> None:
    services = [svc("crave", 0, "1"), svc("prime", 1, "13")]
    links = [Link("crave", "c", "movie", "auto"), Link("prime", PRIME_GTI, "movie", "auto")]
    assert [p.service_id for p in build_plans(services, links, {"crave", "prime"})] == ["crave", "prime"]


def test_rank_services_ignores_services_not_in_order() -> None:
    links = [Link("netflix", "n", "movie", "manual")]
    assert rank_services(["tubi"], links, offered={"netflix", "tubi"}) == [("tubi", None)]


def test_deep_link_plans_come_before_open_plans() -> None:
    services = [svc("prime", 0, "13"), svc("tubi", 1, "41468")]
    plans = build_plans(services, [Link("tubi", "675222", "movie", "auto")], offered={"tubi", "prime"})
    assert [(p.service_id, p.kind) for p in plans] == [("tubi", "deep_link"), ("prime", "open")]


def test_prime_link_from_gti() -> None:
    assert links_from_offers([PRIME])["prime"] == (PRIME_GTI, "movie")
    assert rule_for("prime").post_launch_key == "Select"


import pytest

from tvhub.models import Link, ServiceState, StreamOffer
from tvhub.resolver import RULES, best_link, build_plans, links_from_offers, offered_services, plan_for, rule_for


def svc(id: str, priority: int = 0, channel: str | None = "41468", subscribed: bool = True) -> ServiceState:
    return ServiceState(id=id, name=rule_for(id).name, channel_id=channel, subscribed=subscribed, priority=priority)


def test_best_link_prefers_manual_then_auto() -> None:
    auto = Link("tubi", "1", "movie", "auto")
    auto2 = Link("tubi", "2", "movie", "auto")
    manual = Link("tubi", "3", "movie", "manual")
    assert best_link([auto], "tubi") is auto
    assert best_link([auto, auto2], "tubi") is auto
    assert best_link([auto2, manual], "tubi") is manual
    assert best_link([auto], "prime") is None


def test_build_plans_deep_link() -> None:
    plans = build_plans([svc("tubi")], [Link("tubi", "675222", "movie", "auto")], offered={"tubi"})
    assert len(plans) == 1
    p = plans[0]
    assert (p.service_id, p.service_name, p.kind, p.channel_id) == ("tubi", "Tubi", "deep_link", "41468")
    assert (p.content_id, p.media_type, p.link_source) == ("675222", "movie", "auto")
    assert p.post_launch_key == rule_for("tubi").post_launch_key


def test_build_plans_open_when_offered_without_link() -> None:
    plans = build_plans([svc("tubi")], [], offered={"tubi"})
    assert [(p.kind, p.content_id, p.post_launch_key) for p in plans] == [("open", None, None)]


def test_build_plans_skips_unsubscribed_unknown_channel_and_unoffered() -> None:
    link = [Link("tubi", "1", "movie", "auto")]
    assert build_plans([svc("tubi", subscribed=False)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi", channel=None)], link, offered={"tubi"}) == []
    assert build_plans([svc("tubi")], [], offered=set()) == []


def test_plan_for() -> None:
    tubi = svc("tubi")
    link = Link("tubi", "675222", "movie", "auto")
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


PLEX = StreamOffer(
    "plex", "Plex",
    "https://watch.plex.tv/movie/night-of-the-living-dead-1968?catalog=1&utm_content=5d77683585719b001f3a3946"
    "&utm_medium=deeplink&utm_source=justWatch-v2-catalog&autoplay=1",
)
PLUTO = StreamOffer(
    "plutotv", "Pluto TV", "https://pluto.tv/on-demand/movies/gift-the-2015-1-1?utm_medium=deeplink&utm_source=justwatch"
)


def test_plex_links_use_plex_uri_and_select() -> None:
    rule = rule_for("plex")
    assert (rule.channel_id, rule.post_launch_key) == ("13535", "Select")
    assert rule.post_launch_attempts >= 2  # "Watch now", then the provider menu
    assert links_from_offers([PLEX]) == {"plex": ("plex://movie/5d77683585719b001f3a3946", "movie")}
    assert offered_services([StreamOffer("plexfast", "Plex Live TV", PLEX.target_url)]) == set()


def test_pluto_link_carries_slug_for_core_lookup() -> None:
    assert rule_for("pluto").channel_id == "252585"
    assert links_from_offers([PLUTO]) == {"pluto": ("gift-the-2015-1-1", "movie")}
    assert offered_services([StreamOffer("plutotvfast", "Pluto TV Live", PLUTO.target_url)]) == set()


def test_fawesome_is_open_only() -> None:
    plans = build_plans([svc("fawesome", 0, "48630")], [], offered={"fawesome"})
    assert [(p.service_id, p.kind, p.content_id) for p in plans] == [("fawesome", "open", None)]


NFB = StreamOffer("nfb", "NFB Films", "https://www.nfb.ca/film/physics-of-sorrow/")
NFB_UNDERSCORE = StreamOffer("nfb", "NFB Films", "https://www.nfb.ca/film/amina_profile/")
TV5 = StreamOffer("tv5unis", "TV5+", "https://www.tv5unis.ca/film/some-slug")
TELEQUEBEC = StreamOffer("telequebec", "Télé-Québec", "https://www.telequebec.tv/film/some-slug")
TOUTV = StreamOffer("toutv", "ICI TOU.TV", "https://ici.tou.tv/film/some-slug")


def test_new_rules_channels_and_open_only_kinds() -> None:
    assert rule_for("nfb").channel_id == "27229"
    assert rule_for("tv5").channel_id == "712085"
    assert rule_for("telequebec").channel_id == "594974"
    assert rule_for("toutv").channel_id == "634176"
    # NFB is a deep link; the others are open only.
    assert links_from_offers([NFB]) == {"nfb": ("physics-of-sorrow", "movie")}
    assert links_from_offers([TV5]) == {}
    assert links_from_offers([TELEQUEBEC]) == {}
    assert links_from_offers([TOUTV]) == {}


def test_offer_matching_by_technical_name_and_unrelated_names_do_not_match() -> None:
    assert offered_services([NFB]) == {"nfb"}
    assert offered_services([TV5]) == {"tv5"}
    assert offered_services([TELEQUEBEC]) == {"telequebec"}
    assert offered_services([TOUTV]) == set()  # not in JustWatch CA
    unrelated = [
        StreamOffer("amazonfilmmovement", "Amazon Film Movement", "https://example.test/x"),
        StreamOffer("nfbplus", "NFB Plus", "https://example.test/x"),
        StreamOffer("tv5unisplus", "TV5+ Plus", "https://example.test/x"),
        StreamOffer("telequebecextra", "Télé-Québec Extra", "https://example.test/x"),
    ]
    assert offered_services(unrelated) == set()


def test_nfb_slug_extraction_both_samples() -> None:
    assert links_from_offers([NFB])["nfb"] == ("physics-of-sorrow", "movie")
    assert links_from_offers([NFB_UNDERSCORE])["nfb"] == ("amina_profile", "movie")


def test_tv5_plan_has_no_content_id() -> None:
    plans = build_plans([svc("tv5", channel="712085")], [], offered={"tv5"})
    assert [(p.service_id, p.kind, p.content_id, p.media_type, p.post_launch_key) for p in plans] == [
        ("tv5", "open", None, None, None)
    ]
    assert plan_for(svc("tv5", channel="712085"), [], "open").content_id is None


def test_toutv_open_plan_when_offered_and_subscribed() -> None:
    services = [svc("tubi", 0, "41468"), svc("toutv", 1, "634176")]
    plans = build_plans(services, [Link("tubi", "675222", "movie", "auto")], offered={"tubi", "toutv"})
    assert [(p.service_id, p.kind, p.content_id) for p in plans] == [
        ("tubi", "deep_link", "675222"), ("toutv", "open", None)
    ]


def test_toutv_not_offered_when_unsubscribed() -> None:
    services = [svc("toutv", 1, "634176", subscribed=False)]
    assert build_plans(services, [], offered={"toutv"}) == []


def test_toutv_not_offered_when_not_in_catalog() -> None:
    assert build_plans([svc("toutv", 0, "634176")], [], offered=set()) == []


SHUDDER = StreamOffer("shudder", "Shudder", "https://watch.shudder.com/interstitial/826433")
SHUDDER_AMAZON = StreamOffer(
    "amazonshudder", "Shudder Amazon Channel", "https://watch.shudder.com/interstitial/826433"
)
SHUDDER_APPLETV = StreamOffer(
    "appletvshudder", "Shudder Apple TV Channel", "https://watch.shudder.com/interstitial/826433"
)
MIDNIGHT_PULP = StreamOffer(
    "midnightpulp", "Midnight Pulp",
    "https://www.midnightpulp.com/details/646470ee5d6c15092387cf58/basket-case",
)
MIDNIGHT_PULP_NO_SLUG = StreamOffer(
    "midnightpulp", "Midnight Pulp", "https://www.midnightpulp.com/details/646470ee5d6c15092387cf58"
)
MIDNIGHT_PULP_BAD_ID = StreamOffer(
    "midnightpulp", "Midnight Pulp", "https://www.midnightpulp.com/details/646470ee5d6c15092387cf5/basket-case"
)


def test_shudder_rule_deep_links_including_resold_channels() -> None:
    rule = rule_for("shudder")
    assert (rule.channel_id, rule.app_name_re, rule.post_launch_key) == ("59997", r"^Shudder$", None)
    assert offered_services([SHUDDER]) == {"shudder"}
    assert links_from_offers([SHUDDER]) == {"shudder": ("826433", "movie")}
    assert offered_services([SHUDDER_AMAZON]) == offered_services([SHUDDER_APPLETV]) == {"shudder"}
    # JustWatch gives resold channels Shudder's own interstitial URL, so they deep link too.
    assert links_from_offers([SHUDDER_AMAZON]) == links_from_offers([SHUDDER_APPLETV]) == {"shudder": ("826433", "movie")}
    amazon_url = StreamOffer("amazonshudder", "Shudder Amazon Channel", "https://app.primevideo.com/detail?gti=x")
    assert links_from_offers([amazon_url]) == {}


def test_midnightpulp_rule_deep_links_hex_id() -> None:
    rule = rule_for("midnightpulp")
    assert (rule.channel_id, rule.app_name_re, rule.post_launch_key) == ("17639", r"^Midnight Pulp$", None)
    assert offered_services([MIDNIGHT_PULP]) == {"midnightpulp"}
    assert links_from_offers([MIDNIGHT_PULP]) == {"midnightpulp": ("646470ee5d6c15092387cf58", "movie")}
    assert links_from_offers([MIDNIGHT_PULP_NO_SLUG]) == {"midnightpulp": ("646470ee5d6c15092387cf58", "movie")}
    assert links_from_offers([MIDNIGHT_PULP_BAD_ID]) == {}


def test_build_plans_includes_shudder_and_midnightpulp_in_priority_order() -> None:
    services = [svc("shudder", 0, "59997"), svc("midnightpulp", 1, "17639")]
    links = [
        Link("shudder", "826433", "movie", "auto"),
        Link("midnightpulp", "646470ee5d6c15092387cf58", "movie", "auto"),
    ]
    plans = build_plans(services, links, offered={"shudder", "midnightpulp"})
    assert [(p.service_id, p.kind, p.channel_id, p.content_id, p.post_launch_key) for p in plans] == [
        ("shudder", "deep_link", "59997", "826433", None),
        ("midnightpulp", "deep_link", "17639", "646470ee5d6c15092387cf58", None),
    ]
    assert [p.service_id for p in build_plans(list(reversed(services)), list(reversed(links)),
                                              {"shudder", "midnightpulp"})] == ["shudder", "midnightpulp"]


def test_youtube_is_open_only_and_matches_no_justwatch_offer() -> None:
    assert rule_for("youtube").channel_id == "837"
    premium = StreamOffer("youtubered", "YouTube Premium", "https://www.youtube.com/watch?v=abcdefghijk")
    assert offered_services([premium]) == set()
    assert links_from_offers([premium]) == {}


def test_youtube_rule_selects_profile_after_launch() -> None:
    rule = rule_for("youtube")
    assert rule.post_launch_key == "Select"
    assert rule.post_launch_attempts == 3
    assert rule.post_launch_settle_s > 0
    assert rule.post_launch_retry_s > 0


def _rental(service_id: str, kind: RentalKind = "rent", url: str | None = "https://store/x") -> RentalOffer:
    return RentalOffer(service_id, service_id, kind, "CA$ 1", (), False, url)


def _ids(rentals: list[RentalOffer]) -> list[tuple[str, str]]:
    return [(r.service_id, r.kind) for r in rank_rentals(rentals)]


def test_rentals_follow_store_order_not_price_order() -> None:
    cheapest_first = [_rental("itunes"), _rental("cineplex"), _rental("plex"), _rental("amazon")]
    assert _ids(cheapest_first) == [("amazon", "rent"), ("plex", "rent"), ("itunes", "rent"), ("cineplex", "rent")]


def test_unlisted_stores_come_last_in_their_cheapest_first_order() -> None:
    assert _ids([_rental("newstore"), _rental("otherstore"), _rental("bloodstream")]) == [
        ("bloodstream", "rent"), ("newstore", "rent"), ("otherstore", "rent"),
    ]


def test_rent_comes_before_buy_at_the_same_store() -> None:
    assert _ids([_rental("amazon", "buy"), _rental("amazon", "rent")]) == [("amazon", "rent"), ("amazon", "buy")]


def test_stores_the_tv_can_rent_from_come_before_the_others() -> None:
    assert _ids([_rental("flixfling"), _rental("newstore"), _rental("cineplex")]) == [
        ("cineplex", "rent"), ("flixfling", "rent"), ("newstore", "rent"),
    ]


def test_rental_app_deep_links_prime_and_plex_and_opens_apple_tv() -> None:
    gti = "amzn1.dv.gti.77d12857-eaab-4dd4-a69c-ebb823aa54b8"
    assert rental_app(_rental("amazon", url=f"https://app.primevideo.com/detail?gti={gti}")) == RentalApp(
        "prime", "Prime Video", gti
    )
    plex_url = "https://watch.plex.tv/movie/drive-my-car?utm_content=5d776d1747dd6e001f6d0a3b"
    assert rental_app(_rental("plex", url=plex_url)) == RentalApp("plex", "Plex", "plex://movie/5d776d1747dd6e001f6d0a3b")
    assert rental_app(_rental("itunes", url="https://tv.apple.com/ca/movie/x")) == RentalApp("appletv", "Apple TV", None)
    assert rental_app(_rental("amazon", url=None)) == RentalApp("prime", "Prime Video", None)
    assert rental_app(_rental("cineplex")) == RentalApp("cosmogo", "CosmoGO", None)
    assert rental_app(_rental("flixfling")) is None


def test_rental_plan_never_presses_a_key_after_launch() -> None:
    # Prime and Plex press Select after a free film opens; on a rent page that could pay.
    plan = rental_plan("prime", "amzn1.dv.gti.x")
    assert (plan.kind, plan.channel_id, plan.content_id, plan.post_launch_key) == ("deep_link", "13", "amzn1.dv.gti.x", None)
    assert rental_plan("appletv", None).kind == "open"


def test_rental_plan_rejects_apps_that_are_not_rental_stores() -> None:
    with pytest.raises(ValueError):
        rental_plan("tubi", None)


def test_app_toutv_service_agrees_with_rule_name() -> None:
    """ADR 0007: the backend owns Service names, so the app's copy must carry a test it agrees."""
    import re
    from pathlib import Path

    merge_search = (
        Path(__file__).resolve().parents[1] / "frontend" / "src" / "lib" / "mergeSearch.ts"
    ).read_text(encoding="utf-8")
    match = re.search(r"TOUTV_SERVICE = '([^']+)'", merge_search)
    assert match is not None, "TOUTV_SERVICE not found in frontend/src/lib/mergeSearch.ts"
    assert match.group(1) == rule_for("toutv").name
