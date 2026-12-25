"""Stand-in for tvhub.youtube.YouTube in Hub/API tests."""

from tvhub.models import YouTubeVideo
from tvhub.youtube import YouTubeError


class StubYouTube:
    def __init__(self, videos: list[YouTubeVideo] | None = None, fail: bool = False, next_page_token: str | None = None) -> None:
        self.videos = list(videos if videos is not None else [])
        self.fail = fail
        self.next_page_token = next_page_token
        self.calls = 0
        self.page_tokens: list[str | None] = []
        self.queries: list[tuple[str, str | None]] = []

    def search(self, query: str) -> list[YouTubeVideo]:
        videos, _ = self.search_paged(query)
        return videos

    def search_paged(
        self, query: str, page_token: str | None = None, max_results: int = 20, video_type: str | None = None
    ) -> tuple[list[YouTubeVideo], str | None]:
        self.calls += 1
        self.page_tokens.append(page_token)
        self.queries.append((query, video_type))
        if self.fail:
            raise YouTubeError("YouTube unreachable: no route")
        return list(self.videos), self.next_page_token
