"""Training labels from diary ratings: a hit is a rating of 3★ or more."""

HIT_RATING = 3.0


def is_hit(rating: float | None) -> bool:
    return rating is not None and rating >= HIT_RATING


def is_positive(rating: float | None, liked: bool, abandoned: bool) -> bool:
    """Whether a diary film counts as a positive film: liked or rated 3★+, and not abandoned."""
    return not abandoned and (liked or is_hit(rating))
