from tvhub.library import FilmMeta
from tvhub.taste import DiaryFilm, build_weights, genre_penalties, genre_penalty, love_seeds, normalized_fits, raw_fit


def m(i, directors=(), cast=(), keywords=(), release="1990-01-01"):
    return FilmMeta(i, directors, cast, keywords, (), release, 7.0, 1000)


def test_loved_director_outranks_disliked_one():
    w = build_weights([
        DiaryFilm(m(1, directors=((10, "A"),)), 5.0, True),
        DiaryFilm(m(2, directors=((20, "B"),)), 1.5, False),
    ])
    fits = normalized_fits([m(3, directors=((10, "A"),)), m(4, directors=((20, "B"),))], w)
    assert fits[3] == 100.0 and fits[4] == 0.0


def test_unrated_liked_counts_positive_and_unknown_features_score_zero():
    w = build_weights([DiaryFilm(m(1, keywords=((5, "heist"),)), None, True)])
    assert w.keywords[5] == 1.0
    assert raw_fit(m(9, keywords=((6, "x"),), release=None), w) == 0.0


def test_love_seeds_take_top_rated_films_of_favourite_directors():
    lynch = ((1, "David Lynch"),)
    films = [
        DiaryFilm(m(1, directors=lynch), 5.0, True, "Lost Highway"),
        DiaryFilm(m(2, directors=lynch), 4.5, False, "Eraserhead"),
        DiaryFilm(m(3, directors=lynch), 4.0, False, "Dune"),
        DiaryFilm(m(4, directors=lynch), 4.0, True, "Blue Velvet"),
        DiaryFilm(m(5, directors=lynch), 3.5, True, "Wild at Heart"),  # below the love threshold
        DiaryFilm(m(6, directors=((2, "François Truffaut"),)), 5.0, False, "Day for Night"),
        DiaryFilm(m(7, directors=((3, "Ridley Scott"),)), 5.0, False, "Alien"),  # not a favourite
    ]
    seeds = love_seeds(films, ["david lynch", "francois truffaut"])
    assert seeds == {1: "Lost Highway", 2: "Eraserhead", 4: "Blue Velvet", 6: "Day for Night"}


def test_equal_fits_normalize_to_50():
    assert normalized_fits([m(1), m(2)], build_weights([])) == {1: 50.0, 2: 50.0}


def test_rating_and_liked_weights():
    w = build_weights([
        DiaryFilm(m(1, keywords=((1, "a"),)), 4.0, False),
        DiaryFilm(m(2, keywords=((1, "a"),)), 4.0, True),
    ])
    assert w.keywords[1] == 1.25


def test_unrated_unliked_contributes_nothing():
    w = build_weights([DiaryFilm(m(1, keywords=((1, "a"),)), None, False)])
    assert w.keywords == {}


def test_cast_uses_top_five_and_score_uses_top_three():
    cast = tuple((i, f"C{i}") for i in range(1, 8))
    w = build_weights([DiaryFilm(m(1, cast=cast), 5.0, False)])
    assert set(w.cast) == {1, 2, 3, 4, 5}
    target = m(2, cast=tuple((i, f"C{i}") for i in range(1, 6)), release=None)
    assert raw_fit(target, w) == 0.2 * 2.0


def test_vote_average_never_influences_fit():
    low = FilmMeta(1, ((10, "A"),), (), (), (), "1990-01-01", 1.0, 1)
    high = FilmMeta(1, ((10, "A"),), (), (), (), "1990-01-01", 9.9, 999999)
    w = build_weights([DiaryFilm(m(1, directors=((10, "A"),)), 5.0, False)])
    assert raw_fit(low, w) == raw_fit(high, w)


def test_malformed_release_date_yields_no_decade():
    w = build_weights([DiaryFilm(m(1, release="abcd-01-01"), 5.0, False)])
    assert w.decades == {}
    assert raw_fit(m(2, release="20x4-01-01"), w) == 0.0


def test_abandoned_film_weighs_minus_three_even_when_rated():
    w = build_weights([DiaryFilm(m(1, keywords=((1, "a"),)), 4.5, True, "Quit", abandoned=True)])
    assert w.keywords[1] == -3.0


def test_genre_penalty_fades_linearly_over_60_days():
    assert genre_penalties([(("Romance",), 0)]) == {"Romance": 1.0}
    assert genre_penalties([(("Romance",), 30)]) == {"Romance": 0.5}
    assert genre_penalties([(("Romance",), 60)]) == {}


def test_genre_penalty_splits_across_genres_and_stacks():
    p = genre_penalties([(("Comedy", "Romance"), 0), (("Romance",), 0)])
    assert p == {"Comedy": 0.5, "Romance": 1.5}
    assert genre_penalty(("Horror", "Comedy"), p) == 10.0
    assert genre_penalty(("Romance",), p) == 30.0


def test_genre_penalty_is_capped_at_40():
    p = genre_penalties([(("Romance",), 0)] * 5)
    assert genre_penalty(("Romance",), p) == 40.0


def test_answer_without_genres_is_ignored():
    assert genre_penalties([((), 0)]) == {}
