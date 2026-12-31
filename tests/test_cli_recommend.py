from tvhub import db, identity, library
from tvhub.cli import main
from tvhub.library import ItemRow


def _item(conn, tmdb_id, position, title, year, score, source, reason) -> ItemRow:
    return ItemRow(
        position=position,
        film_id=identity.find_or_create(conn, title=title, year=year, tmdb_id=tmdb_id),
        title=title,
        year=year,
        poster_url=None,
        available=None,
        source=source,
        score=score,
        pool_score=None,
        llm_confidence=None,
        reason=reason,
        slot=None,
        taste_score=None,
        vote_average=None,
        vote_count=None,
        ranker_fit=None,
    )


def _config(tmp_path, seed=None):
    path = tmp_path / "t.db"
    conn = db.connect(path)
    try:
        if seed:
            with conn:
                seed(conn)
    finally:
        conn.close()
    cfg = tmp_path / "c.toml"
    cfg.write_text(f'db_path = "{path.as_posix()}"\n')
    return cfg


def _seed(conn) -> None:
    old = library.create_recommendation_batch(conn, "2026-12-01T00:00:00+00:00", None)
    later = _item(conn, 103, 0, "Later", 1999, 6.0, "tmdb", "")
    library.add_recommendation_items(conn, old, [later])
    library.finish_recommendation_batch(conn, old, "ok")
    later_id = library.recommendation_items(conn, old)[0]["id"]
    library.set_recommendation_feedback(conn, later_id, "not_seen", "2026-12-02T00:00:00+00:00")
    library.upsert_recommendation_exclusion(conn, later.film_id, "not_seen", "2026-12-02T00:00:00+00:00")

    ok = library.create_recommendation_batch(conn, "2026-12-10T00:00:00+00:00", None)
    library.add_recommendation_items(conn, ok, [
        _item(conn, 101, 0, "Alpha", 2000, 8.5, "llm", "fits taste"),
        _item(conn, 102, 1, "Beta", None, 7.0, "both", ""),
    ])
    library.finish_recommendation_batch(conn, ok, "ok")

    failed = library.create_recommendation_batch(conn, "2026-12-20T00:00:00+00:00", None)
    library.finish_recommendation_batch(conn, failed, "failed", error="TMDB unavailable")


def test_recommend_show_prints_batch_maybe_later_and_last_error(tmp_path, capsys):
    main(["--config", str(_config(tmp_path, _seed)), "recommend", "show"])
    assert capsys.readouterr().out.splitlines() == [
        "Last refresh failed: TMDB unavailable",
        "Batch 2 — generated 2026-12-10T00:00:00+00:00 — 2 picks",
        " 1. Alpha (2000) — 8.5 [llm]",
        "    fits taste",
        " 2. Beta (?) — 7 [both]",
        "Maybe later:",
        "  - Later (1999)",
    ]


def test_recommend_show_without_a_batch(tmp_path, capsys):
    main(["--config", str(_config(tmp_path)), "recommend", "show"])
    assert capsys.readouterr().out == "No recommendations yet.\n"
