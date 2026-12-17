"""Per-service deep-link rules and play-plan ordering. Pure: no I/O."""

import re
from dataclasses import dataclass

from .models import StreamOffer


@dataclass(frozen=True)
class ServiceRule:
    id: str
    name: str
    channel_id: str | None  # None: found in /query/apps by app_name_re
    app_name_re: str
    offer_service_re: str  # matched against JustWatch's package technicalName
    url_re: str  # group 1 = Roku contentId
    media_type: str = "movie"
    post_launch_key: str | None = None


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
)
_BY_ID = {r.id: r for r in RULES}


def rule_for(service_id: str) -> ServiceRule:
    return _BY_ID[service_id]


def _rule_for_offer(offer: StreamOffer) -> ServiceRule | None:
    return next((r for r in RULES if re.search(r.offer_service_re, offer.service_id)), None)


def offered_services(offers: list[StreamOffer]) -> set[str]:
    return {rule.id for o in offers if (rule := _rule_for_offer(o)) is not None}


def links_from_offers(offers: list[StreamOffer]) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}
    for offer in offers:
        rule = _rule_for_offer(offer)
        if rule is None or rule.id in found:
            continue
        if m := re.search(rule.url_re, offer.target_url):
            found[rule.id] = (m.group(1), rule.media_type)
    return found
