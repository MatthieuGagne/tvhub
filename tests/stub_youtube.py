"""Stand-in for tvhub.youtube.YouTube in Hub/API tests."""

from tvhub.models import YouTubeVideo
from tvhub.youtube import YouTubeError


class StubYouTube:
    def __init__(self, videos: list[YouTubeVideo] | None = None, fail: bool = False) -> None:
        self.videos = list(videos if videos is not None else [])
        self.fail = fail
        self.calls = 0

    def search(self, query: str) -> list[YouTubeVideo]:
        self.calls += 1
        if self.fail:
            raise YouTubeError("YouTube unreachable: no route")
        return list(self.videos)
