"""A tiny ml-32m-shaped zip for job tests."""

import zipfile
from pathlib import Path


def write_zip(path: Path, ratings: list[tuple[int, int, float]], links: dict[int, int | None]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "ml-32m/ratings.csv",
            "userId,movieId,rating,timestamp\n" + "".join(f"{u},{m},{r},0\n" for u, m, r in ratings),
        )
        z.writestr(
            "ml-32m/links.csv",
            "movieId,imdbId,tmdbId\n" + "".join(f"{m},0,{'' if t is None else t}\n" for m, t in links.items()),
        )
    return path
