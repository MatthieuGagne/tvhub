import numpy as np

from fake_embedder import FakeEmbedder
from tvhub.library import FilmMeta
from tvhub.reco.embed import film_text, top_k_cosine


def test_film_text_includes_what_describes_the_film():
    m = FilmMeta(1, ((9, "George A. Romero"),), (), ((5, "zombie"),), ("Horror",), "2005-06-24", 6.2, 900,
                 overview="The dead walk.")
    text = film_text(m)
    for part in ("Horror", "George A. Romero", "zombie", "The dead walk."):
        assert part in text


def test_top_k_cosine_finds_the_closest_and_skips_self():
    e = FakeEmbedder().embed(["zombie siege horror", "zombie horror mall", "romantic paris comedy"])
    idx, score = top_k_cosine(e, e, 1, exclude_self=True)
    assert idx[0, 0] == 1 and idx[1, 0] == 0  # row 2 shares no words: its neighbour is arbitrary
    assert score[0, 0] > 0


def test_top_k_cosine_for_an_outside_query():
    e = FakeEmbedder().embed(["zombie siege horror", "romantic paris comedy"])
    q = FakeEmbedder().embed(["zombie horror"])
    idx, _ = top_k_cosine(q, e, 1, exclude_self=False)
    assert idx[0, 0] == 0
