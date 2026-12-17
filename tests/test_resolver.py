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
