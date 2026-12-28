from datetime import date

from tvhub import db, library
from tvhub.library import FilmMeta
from tvhub.models import LogRequest
from tvhub.reco.labels import diary_label, feedback_label, is_hit, is_positive, load_training
from tvhub.taste import DiaryFilm, _w


def film(rating, liked=False, abandoned=False):
    return DiaryFilm(meta=None, rating=rating, liked=liked, abandoned=abandoned)  # type: ignore[arg-type]


def test_diary_label_table():
    assert diary_label(film(5.0)) == (1, 1.5)
    assert diary_label(film(4.5, liked=True)) == (1, 1.5)
    assert diary_label(film(4.0, liked=True)) == (1, 1.5)
    assert diary_label(film(3.0)) == (1, 1.0)
    assert diary_label(film(2.5)) == (0, 0.5)
    assert diary_label(film(2.0)) == (0, 1.0)
    assert diary_label(film(5.0, abandoned=True)) == (0, 1.0)
    assert diary_label(film(None, liked=True)) == (1, 1.5)
    assert diary_label(film(None)) is None


def test_feedback_label():
    assert feedback_label("dismissed", "weak") == (0, 1.0)
    assert feedback_label("seen", None) == (1, 1.0)
    assert feedback_label("dismissed", "known") is None
    assert feedback_label("dismissed", "mood") is None
    assert feedback_label("not_seen", None) is None


def test_taste_weight_offset_is_2_5():
    assert _w(DiaryFilm(meta=None, rating=3.0, liked=False)) == 0.5  # type: ignore[arg-type]


def test_is_hit_threshold_is_three_stars():
    assert is_hit(3.0) and not is_hit(2.5) and not is_hit(None)


def test_is_positive_is_liked_or_rated_three_stars_and_up_unless_abandoned():
    assert is_positive(5.0, False, False)
    assert is_positive(3.0, False, False)
    assert is_positive(None, True, False)
    assert not is_positive(2.0, False, False)
    assert not is_positive(None, False, False)
    assert not is_positive(4.0, True, True)


def test_rated_history_keeps_latest_rating(tmp_path):
    conn = db.connect(tmp_path / "h.db")
    try:
        with conn:
            fid = library.find_or_create_film(conn, title="A", year=1990, tmdb_id=10)
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2025, 1, 1), rating=2.0), origin="app")
            library.add_diary_entry(conn, fid, LogRequest(watched_date=date(2026, 6, 1), rating=4.0), origin="app")
            library.find_or_create_film(conn, title="No tmdb", year=1990)
        rows = library.rated_history(conn)
    finally:
        conn.close()
    assert [(r["tmdb_id"], r["rating"]) for r in rows] == [(10, 4.0)]


def test_load_training_combines_diary_and_feedback_labels(tmp_path):
    conn = db.connect(tmp_path / "l.db")
    try:
        with conn:
            library.put_tmdb_meta(
                conn,
                [
                    FilmMeta(10, (), (), (), (), "1990-01-01", 7.0, 1000),
                    FilmMeta(20, (), (), (), (), "1990-01-01", 7.0, 1000),
                    FilmMeta(30, (), (), (), (), "1990-01-01", 7.0, 1000),
                ],
                "2026-12-01T00:00:00+00:00",
            )
            diary_id = library.find_or_create_film(conn, title="Diary", year=1990, tmdb_id=10)
            library.add_diary_entry(
                conn, diary_id, LogRequest(watched_date=date(2025, 1, 1), rating=5.0), origin="app"
            )
            batch = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", "m")
            items = []
            for pos, (title, tmdb_id) in enumerate(
                [("Diary", 10), ("Weak", 20), ("Seen", 30), ("Meta-less", 40), ("No tmdb", None)],
                start=1,
            ):
                fid = library.find_or_create_film(conn, title=title, year=1990, tmdb_id=tmdb_id)
                items.append(
                    library.ItemRow(
                        position=pos, film_id=fid, title=title, year=1990, poster_url=None,
                        available=None, source="tmdb", score=50.0, pool_score=None, llm_confidence=None,
                        reason="r", slot="gem", taste_score=50.0, director_boost=0.0,
                        llm_rank_score=None, vote_average=7.0, vote_count=500, ranker_fit=None,
                    )
                )
            library.add_recommendation_items(conn, batch, items)
            by_title = {
                r["title"]: r["id"]
                for r in conn.execute("SELECT id, title FROM recommendation_item").fetchall()
            }
            for title, status, reason in [
                ("Diary", "dismissed", "weak"),
                ("Weak", "dismissed", "weak"),
                ("Seen", "seen", None),
                ("No tmdb", "dismissed", "weak"),
            ]:
                library.set_recommendation_feedback(conn, by_title[title], status, "2026-12-10T00:00:00+00:00")
                if reason is not None:
                    library.set_feedback_reason(conn, by_title[title], reason)
        training = load_training(conn)
    finally:
        conn.close()
    assert {meta.tmdb_id: label for meta, label in training} == {
        10: (1, 1.5),
        20: (0, 1.0),
        30: (1, 1.0),
    }

