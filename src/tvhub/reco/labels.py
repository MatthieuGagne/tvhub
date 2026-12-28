"""Training labels from diary ratings and recommendation feedback."""

import sqlite3

from .. import library
from ..library import FilmMeta
from ..taste import DiaryFilm

HIT_RATING = 3.0


def diary_label(f: DiaryFilm) -> tuple[int, float] | None:
    if f.abandoned:
        return (0, 1.0)
    if f.rating is None:
        return (1, 1.5) if f.liked else None
    if f.liked or f.rating >= 4.5:
        return (1, 1.5)
    if is_hit(f.rating):
        return (1, 1.0)
    if f.rating == 2.5:
        return (0, 0.5)
    return (0, 1.0)


def feedback_label(feedback: str | None, reason: str | None) -> tuple[int, float] | None:
    if feedback == "dismissed" and reason == "weak":
        return (0, 1.0)
    if feedback == "seen":
        return (1, 1.0)  # seen_session_answer stores no rating
    return None


def load_training(conn: sqlite3.Connection) -> list[tuple[FilmMeta, tuple[int, float]]]:
    from . import evaluate

    metas: dict[int, FilmMeta] = {}
    rows: dict[int, tuple[FilmMeta, tuple[int, float]]] = {}
    for f in evaluate.load_history(conn):
        label = diary_label(f)
        if label is not None:
            rows[f.meta.tmdb_id] = (f.meta, label)
            metas[f.meta.tmdb_id] = f.meta
    feedback = conn.execute(
        """SELECT f.tmdb_id, i.feedback, i.feedback_reason FROM recommendation_item i
           JOIN film f ON f.id = i.film_id
           WHERE i.feedback IN ('seen', 'dismissed') AND i.feedback_reason IS NOT 'mood'"""
    ).fetchall()
    missing = {r["tmdb_id"] for r in feedback if r["tmdb_id"] is not None} - set(metas)
    metas.update(library.get_tmdb_meta(conn, list(missing)))
    for r in feedback:
        tid = r["tmdb_id"]
        if tid is None or tid in rows or tid not in metas:
            continue
        label = feedback_label(r["feedback"], r["feedback_reason"])
        if label is not None:
            rows[tid] = (metas[tid], label)
    return list(rows.values())


def is_hit(rating: float | None) -> bool:
    return rating is not None and rating >= HIT_RATING


def is_positive(rating: float | None, liked: bool, abandoned: bool) -> bool:
    """Whether a diary film counts as a positive film: liked or rated 3★+, and not abandoned."""
    return not abandoned and (liked or is_hit(rating))
