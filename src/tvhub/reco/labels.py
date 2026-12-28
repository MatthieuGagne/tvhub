"""Training labels from diary ratings: a hit is a rating of 3★ or more; favourites weigh more."""

HIT_RATING = 3.0
FAVOURITE_RATING = 4.5


def is_hit(rating: float | None) -> bool:
    return rating is not None and rating >= HIT_RATING


def label(rating: float | None, liked: bool, abandoned: bool) -> tuple[int, float] | None:
    """(y, weight) for one diary film, or None when it says nothing about taste."""
    if abandoned:
        return 0, 1.0
    if liked or (rating is not None and rating >= FAVOURITE_RATING):
        return 1, 1.5
    if rating is None:
        return None
    if rating >= HIT_RATING:
        return 1, 1.0
    if rating >= 2.5:
        return 0, 0.5
    return 0, 1.0

