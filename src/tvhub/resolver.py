"""Per-service deep-link rules and play-plan ordering. Pure: no I/O."""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from .models import Link, Plan, PlanKind, RentalApp, RentalOffer, ServiceState, StreamOffer, WatchOption


@dataclass(frozen=True)
class ServiceRule:
    id: str
    name: str
    channel_id: str | None  # None: found in /query/apps by app_name_re
    app_name_re: str
    offer_service_re: str  # matched against JustWatch's package technicalName
    url_re: str  # group 1 = Roku contentId
    content_id_prefix: str = ""  # prepended to group 1
    media_type: str = "movie"
    post_launch_key: str | None = None
    post_launch_settle_s: float = 0.0
    post_launch_attempts: int = 1
    post_launch_retry_s: float = 0.0


RULES: tuple[ServiceRule, ...] = (
    ServiceRule(
        id="tubi",
        name="Tubi",
        channel_id="41468",
        app_name_re=r"^Tubi",
        offer_service_re=r"^tubitv$",
        url_re=r"tubitv\.com/movies/(\d+)",
        post_launch_key=None,  # Checkpoint 1: the deep link starts playback without a key
    ),
    ServiceRule(
        id="prime",
        name="Prime Video",
        channel_id="13",
        app_name_re=r"^Prime Video",
        offer_service_re=r"^amazonprimevideo(withads)?$",
        url_re=r"[?&]gti=(amzn1\.dv\.gti\.[0-9a-f-]+)",
        post_launch_key="Select",  # Checkpoint 7a: GTI launches the profile picker; Select picks the profile
        post_launch_settle_s=15.0,  # C7b: the picker ignores keys for ~15-19 s after launch
        post_launch_attempts=3,  # C7b: an accepted press can take 4-8 s to show; retry if still close
        post_launch_retry_s=10.0,  # C7b: poll media-player for up to 10 s after each press
    ),
    ServiceRule(
        id="crave",
        name="Crave",
        channel_id=None,  # discovered from /query/apps
        app_name_re=r"^Crave",
        # JustWatch CA can list a title only under the resold Amazon channel; the catalog is Crave's own.
        offer_service_re=r"^(amazon)?crave$",
        url_re=r"(?!)",  # 2026-12-16: the Roku Crave app ignored crave.ca ids (Checkpoint 8a); open-channel only
        post_launch_key=None,
    ),
    ServiceRule(
        id="disney",
        name="Disney+",
        channel_id="291097",
        app_name_re=r"^Disney Plus$",
        offer_service_re=r"^disneyplus$",
        url_re=r"disneyplus\.com/(?:(?:play|video)/|browse/entity-)([a-f0-9-]+)",
        post_launch_key="Select",  # 2026-12-17: profile picker; Select picks the default profile and playback starts
        post_launch_settle_s=5.0,
        # 2026-12-17: a Select pressed before the picker is ready is dropped silently (5 s and 10 s settles
        # both stuck on the picker). A Select on the ready picker opened the player 13 s later, so re-press
        # only after 25 s with the player still closed; a re-press while it loads would pause playback.
        post_launch_attempts=3,
        post_launch_retry_s=25.0,
    ),
    ServiceRule(
        id="appletv",
        name="Apple TV",
        channel_id="551012",
        app_name_re=r"^Apple TV$",
        offer_service_re=r"^appletvplus$",
        url_re=r"(?!)",  # 2026-12-17: the Roku Apple TV app ignores deep links; open-channel only
        post_launch_key=None,
    ),
    ServiceRule(
        id="nfb",
        name="NFB/ONF",
        channel_id="27229",
        app_name_re=r"^NFB Films \(ONF\)$",
        offer_service_re=r"^nfb$",
        url_re=r"nfb\.ca/film/([a-z0-9_-]+)",
        post_launch_key=None,
    ),
    ServiceRule(
        id="tv5",
        name="TV5+",
        channel_id="712085",
        app_name_re=r"^TV5\+$",
        offer_service_re=r"^tv5unis$",
        url_re=r"(?!)",  # 2026-12-17: passing a contentId crashes the TV5+ app; open-channel only
        post_launch_key=None,
    ),
    ServiceRule(
        id="telequebec",
        name="Télé-Québec",
        channel_id="594974",
        app_name_re=r"^Télé-Québec$",
        offer_service_re=r"^telequebec$",
        url_re=r"(?!)",  # 2026-12-17: the Roku Télé-Québec app ignores contentIds; open-channel only
        post_launch_key=None,
    ),
    ServiceRule(
        id="toutv",
        name="ICI TOU.TV",
        channel_id="634176",
        app_name_re=r"^ICI TOU\.TV$",
        offer_service_re=r"(?!)",  # not in JustWatch CA
        url_re=r"(?!)",  # 2026-12-17: not in JustWatch CA; core adds "toutv" to offered when the film is in the TOU.TV catalog
        post_launch_key=None,
    ),
    ServiceRule(
        id="shudder",
        name="Shudder",
        channel_id="59997",
        app_name_re=r"^Shudder$",
        offer_service_re=r"^(amazon|appletv)?shudder$",  # resold channels carry Shudder's own catalog
        url_re=r"watch\.shudder\.com/interstitial/(\d+)",
        post_launch_key=None,  # 2026-12-16: deep link played the film directly with no key press or profile picker
    ),
    ServiceRule(
        id="midnightpulp",
        name="Midnight Pulp",
        channel_id="17639",
        app_name_re=r"^Midnight Pulp$",
        offer_service_re=r"^midnightpulp$",
        url_re=r"midnightpulp\.com/details/([0-9a-f]{24})(?:/|$)",
        post_launch_key=None,  # 2026-12-16: deep link played the film directly with no key press
    ),
    ServiceRule(
        id="pluto",
        name="Pluto TV",
        channel_id="252585",
        app_name_re=r"^Pluto TV",
        offer_service_re=r"^plutotv$",
        # group 1 is the page slug; core swaps it for the 24-hex content id (Pluto.content_id).
        url_re=r"pluto\.tv/on-demand/movies/([a-z0-9-]+)",
        post_launch_key=None,  # 2026-12-17: the 24-hex id plays the film directly; the slug opens Pluto home
    ),
    ServiceRule(
        id="plex",
        name="Plex",
        channel_id="13535",
        app_name_re=r"^Plex - Free",
        offer_service_re=r"^plex$",
        url_re=r"watch\.plex\.tv/movie/[^?]+\?(?:[^#]*&)?utm_content=([0-9a-f]{24})",
        content_id_prefix="plex://movie/",  # 2026-12-17: the bare id opens Plex home; plex://movie/<id> the detail page
        # 2026-12-17: Select on "Watch now" opens a provider menu; a second Select picks
        # "Plex Free On Demand" (listed first) and playback starts.
        post_launch_key="Select",
        post_launch_settle_s=8.0,
        post_launch_attempts=3,  # presses stop once the player opens, so playback is never paused
        post_launch_retry_s=10.0,
    ),
    ServiceRule(
        id="fawesome",
        name="Fawesome",
        channel_id="48630",
        app_name_re=r"^Fawesome - Free",
        offer_service_re=r"(?!)",  # 2026-12-17: not in JustWatch CA
        url_re=r"(?!)",  # open-channel only
        post_launch_key=None,
    ),
    ServiceRule(
        id="youtube",
        name="YouTube",
        channel_id="837",
        app_name_re=r"^YouTube$",
        offer_service_re=r"(?!)",  # 2026-12-19: JustWatch CA has no free YouTube package (only youtubered = Premium, youtubesports)
        url_re=r"(?!)",  # 2026-12-19: no JustWatch offers, so no video ids to deep link; open-channel / attach only
        post_launch_key="Select",  # 2026-12-24: deep link lands on "Who's watching?"; Select picks the last-used profile
        post_launch_settle_s=15.0,  # the picker ignores early keys; conservative, modeled on Prime
        post_launch_attempts=3,
        post_launch_retry_s=20.0,  # poll media-player up to 20 s after each press before re-pressing
    ),
)
_BY_ID = {r.id: r for r in RULES}


def rule_for(service_id: str) -> ServiceRule:
    return _BY_ID[service_id]


def _rule_for_package(package_id: str) -> ServiceRule | None:
    return next((r for r in RULES if re.search(r.offer_service_re, package_id)), None)


def _rule_for_offer(offer: StreamOffer) -> ServiceRule | None:
    return _rule_for_package(offer.service_id)


def offered_services(offers: list[StreamOffer]) -> set[str]:
    return {rule.id for o in offers if (rule := _rule_for_offer(o)) is not None}


# JustWatch's own channels; never a service you would pick.
_HIDDEN_PACKAGE = re.compile(r"^justwatch")
# Resold channels and price tiers of a service, e.g. "Crave Amazon Channel", "Netflix Standard with Ads".
_VARIANT_SUFFIX = re.compile(
    r"\s+(?:amazon channel|apple tv channel|(?:standard |basic )?with ads|premium|kids)$", re.IGNORECASE
)


def _service_key(name: str) -> str:
    """"Paramount+" and "Paramount Plus" are the same service."""
    return " ".join(name.casefold().replace("+", " plus").split())


def is_hidden_package(package_id: str) -> bool:
    """JustWatch's own channels and stores, never a service you would pick."""
    return _HIDDEN_PACKAGE.search(package_id) is not None


def _content_id(rule: ServiceRule, url: str | None) -> str | None:
    """The Roku contentId a store or service link carries, per the rule's `url_re`."""
    m = re.search(rule.url_re, url) if url else None
    return rule.content_id_prefix + m.group(1) if m else None


# Rent/buy stores whose Roku app is on the TV, best first, by JustWatch technicalName. Streaming services reuse
# their rule; CosmoGO is a store only, kept out of RULES so it isn't listed among your services (deep link untested).
RENTAL_STORE_APPS: dict[str, ServiceRule] = {
    "amazon": _BY_ID["prime"],
    "plex": _BY_ID["plex"],
    "itunes": _BY_ID["appletv"],
    "cineplex": ServiceRule(
        id="cosmogo", name="CosmoGO", channel_id="47006", app_name_re=r"^CosmoGO", offer_service_re=r"(?!)",
        url_re=r"(?!)",
    ),
}
_RENTAL_APPS_BY_ID = {a.id: a for a in RENTAL_STORE_APPS.values()}
# Every JustWatch CA rent/buy store (2026-12-28), best first: the TV's apps, then stores with a Roku app you could
# install, then none. YouTube, found apart (`youtube_rental`), beats them all.
RENTAL_STORE_ORDER = (
    *RENTAL_STORE_APPS,
    "viki", "eventive", "joltfilm", "flixfling",
    "tenk", "bloodstream", "artify", "movieme", "pijamafilms",
)
_RENTAL_RANK = {store: i for i, store in enumerate(RENTAL_STORE_ORDER)}


def rental_app(offer: RentalOffer) -> RentalApp | None:
    """The Roku app renting `offer` on the TV, on the film's page when the store link gives its id."""
    rule = RENTAL_STORE_APPS.get(offer.service_id)
    return RentalApp(rule.id, rule.name, _content_id(rule, offer.url)) if rule else None


def rental_plan(service_id: str, content_id: str | None) -> Plan:
    """Open a store's Roku app to rent. No post-launch key: on a rent page, Select could pay."""
    rule = _RENTAL_APPS_BY_ID.get(service_id)
    if rule is None or rule.channel_id is None:
        raise ValueError(f"{service_id!r} is not a rental app")
    return Plan(
        service_id=rule.id, service_name=rule.name, kind="deep_link" if content_id else "open",
        channel_id=rule.channel_id, content_id=content_id, media_type=rule.media_type if content_id else None,
        post_launch_key=None, link_source=None,
    )


def rank_rentals(rentals: Sequence[RentalOffer]) -> list[RentalOffer]:
    """Best rent/buy offer first: store order (the TV's apps first), then rent before buy.

    Ties keep `rentals`' order (cheapest first), so the first offer, when its store has a Roku app, is the one to act on.
    """
    return sorted(rentals, key=lambda r: (_RENTAL_RANK.get(r.service_id, len(RENTAL_STORE_ORDER)), r.kind != "rent"))


def where_to_watch(offers: list[StreamOffer], offered: set[str], subscribed: Sequence[str]) -> list[WatchOption]:
    """Every service offering the film, once: yours in `subscribed` order, then the rest in offer order.

    Resold channels and price tiers merge into their service, which is VF when any of them has French
    audio; JustWatch's own channels are hidden.
    """
    shown = [(offer, _rule_for_offer(offer)) for offer in offers if not is_hidden_package(offer.service_id)]
    named = [(rule, rule.name if rule else _VARIANT_SUFFIX.sub("", offer.service_name), offer) for offer, rule in shown]
    french = {_service_key(name) for _, name, offer in named if offer.french_audio}
    options = [
        WatchOption(name, True, _service_key(name) in french)
        for s in subscribed if s in offered for name in (rule_for(s).name,)
    ]
    seen = {_service_key(o.service_name) for o in options}
    for rule, name, _ in named:
        if rule is not None and rule.id in subscribed:
            continue
        if (key := _service_key(name)) not in seen:
            seen.add(key)
            options.append(WatchOption(name, False, key in french))
    return options


def links_from_offers(offers: list[StreamOffer]) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for offer in offers:
        rule = _rule_for_offer(offer)
        if rule is None or rule.id in found:
            continue
        if content_id := _content_id(rule, offer.target_url):
            found[rule.id] = (content_id, rule.media_type)
    return found


# Every service whose JustWatch offer carries a web URL gets "Open on phone": the URL opens the service's
# app (or its website) on the phone. TOU.TV is not a JustWatch offer, so it never has a URL here.

# A resold channel ("Crave Amazon Channel", "Shudder via Amazon/Apple TV") is the service's catalog resold
# by Amazon or Apple TV. When its URL is the reseller's (Prime Video / Apple TV) it would open the wrong app
# for a plan labelled with the service's own name; Shudder's resold channels keep Shudder's own URL, so they stay.
_RESOLD_CHANNEL = re.compile(r"^(?:amazon|appletv)(?:crave|shudder)$")
_RESELLER_URL = re.compile(r"app\.primevideo\.com|tv\.apple\.com")


def offer_target_urls(offers: list[StreamOffer]) -> dict[str, str]:
    """The service's own web URL per service, first offer wins. Unlike links_from_offers it does not need
    the Roku url_re to match — a web URL opens the service's app or site even when its Roku app can't deep link."""
    found: dict[str, str] = {}
    for offer in offers:
        rule = _rule_for_offer(offer)
        if rule is None or rule.id in found:
            continue
        if _RESOLD_CHANNEL.fullmatch(offer.service_id) and _RESELLER_URL.search(offer.target_url):
            continue  # a resold channel whose URL opens the reseller, not the service's own app
        found[rule.id] = offer.target_url
    return found


def _tier(link: Link) -> int:
    return 0 if link.source == "manual" else 1


def best_link(links: list[Link], service_id: str) -> Link | None:
    return min((l for l in links if l.service_id == service_id), key=_tier, default=None)


def _plan(service: ServiceState, link: Link | None) -> Plan:
    if service.channel_id is None:
        raise ValueError(f"service {service.id} has no Roku channel id")
    if link is None:
        return Plan(
            service_id=service.id, service_name=service.name, kind="open", channel_id=service.channel_id,
            content_id=None, media_type=None, post_launch_key=None, link_source=None,
        )
    return Plan(
        service_id=service.id, service_name=service.name, kind="deep_link", channel_id=service.channel_id,
        content_id=link.content_id, media_type=link.media_type,
        post_launch_key=rule_for(service.id).post_launch_key, link_source=link.source,
    )


def _usable(link: Link, offered: set[str]) -> bool:
    """Manual links always count; an auto link only while JustWatch still lists its service."""
    return link.source == "manual" or link.service_id in offered


def rank_services(order: Sequence[str], links: list[Link], offered: set[str]) -> list[tuple[str, Link | None]]:
    """Services to offer for one film: those that play directly, then open-only, each in `order`."""
    usable = [l for l in links if _usable(l, offered)]
    direct: list[tuple[str, Link | None]] = []
    open_only: list[tuple[str, Link | None]] = []
    for service_id in order:
        link = best_link(usable, service_id)
        if link is not None:
            direct.append((service_id, link))
        elif service_id in offered:
            open_only.append((service_id, None))
    return direct + open_only


def ranked_service_names(
    order: Sequence[str],
    links: list[Link],
    offered: set[str],
    *,
    french: set[str] | None = None,
) -> list[str]:
    """Display names of the subscribed services ranked for a film, " VF" when French audio."""
    return [
        rule_for(service_id).name + (" VF" if french and service_id in french else "")
        for service_id, _ in rank_services(order, links, offered)
    ]


def build_plans(services: list[ServiceState], links: list[Link], offered: set[str]) -> list[Plan]:
    playable = {s.id: s for s in services if s.subscribed and s.channel_id is not None}
    order = sorted(playable, key=lambda sid: playable[sid].priority)
    return [_plan(playable[sid], link) for sid, link in rank_services(order, links, offered)]


def plan_for(service: ServiceState, links: list[Link], kind: PlanKind) -> Plan:
    if kind == "open":
        return _plan(service, None)
    link = best_link(links, service.id)
    if link is None:
        raise ValueError(f"no content link for {service.id}")
    return _plan(service, link)
