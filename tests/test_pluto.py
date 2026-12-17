import httpx

from tvhub.pluto import Pluto

SLUG = "gift-the-2015-1-1"
# Trimmed from the real page: other titles' contentIds come before the film's record.
PAGE = (
    '{"contentId":"6474fa6e54afb6001a6531b3","slug":"other-film"}'
    '{"_apiRaw":{"content_id":"645d0a1691275e001a8283d7","slug":"gift-the-2015-1-1",'
    '"aliasContentIds":["645d0a1691275e001a8283d7"],"contentId":"645d0a1691275e001a8283d7"}}'
)


def pluto(status: int, text: str, calls: list[str]) -> Pluto:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(status, text=text)

    return Pluto(transport=httpx.MockTransport(handler))


def test_content_id_reads_the_films_record_and_caches() -> None:
    calls: list[str] = []
    client = pluto(200, PAGE, calls)
    assert client.content_id(SLUG) == "645d0a1691275e001a8283d7"
    assert client.content_id(SLUG) == "645d0a1691275e001a8283d7"
    assert calls == [f"https://pluto.tv/on-demand/movies/{SLUG}"]


def test_content_id_is_none_when_page_missing_or_unparsable() -> None:
    assert pluto(404, "", []).content_id(SLUG) is None
    assert pluto(200, '{"contentId":"6474fa6e54afb6001a6531b3"}', []).content_id(SLUG) is None


def test_content_id_is_none_when_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    assert Pluto(transport=httpx.MockTransport(handler)).content_id(SLUG) is None
