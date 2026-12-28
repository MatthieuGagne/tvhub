"""Training labels from diary ratings: a hit is a rating of 3★ or more."""

HIT_RATING = 3.0


def is_hit(rating: float | None) -> bool:
    return rating is not None and rating >= HIT_RATING

