"""Weekly job: MovieLens crowd neighbours + content neighbours, written as a new active version."""

import logging
import sqlite3
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

import numpy as np

from .. import library
from ..tmdb import Tmdb, TmdbError, TmdbNotFound, fetch_details
from . import artifacts as art
from .ease import NEIGHBOR_K, ease_neighbors, load_movielens
from .embed import Embedder, film_text, top_k_cosine

log = logging.getLogger(__name__)
EMBED_BATCH = 256
TMDB_BATCH = 100
# Films TMDB has deleted or describes without an overview are asked again only after this long.
RECHECK_EMPTY = timedelta(days=30)


@dataclass(frozen=True)
class BuildReport:
    version: int
    crowd_films: int
    content_films: int
    fetched: int


def _catalog_metas(conn: sqlite3.Connection, tmdb: Tmdb, ids: list[int], now: str) -> tuple[dict[int, library.FilmMeta], int]:
    metas = library.get_tmdb_meta(conn, ids, None)
    recheck_after = library.fresh_after(now, RECHECK_EMPTY)
    checked = library.tmdb_details_checked_since(conn, recheck_after)
    missing = [i for i in ids if (i not in metas or metas[i].overview is None) and i not in checked]
    for start in range(0, len(missing), TMDB_BATCH):  # commit per batch: a long first run keeps its progress
        batch = missing[start:start + TMDB_BATCH]
        not_found: list[int] = []

        def on_error(tmdb_id: int, error: TmdbError) -> None:
            if isinstance(error, TmdbNotFound):
                not_found.append(tmdb_id)

        details = fetch_details(tmdb, batch, on_error=on_error)
        fetched = [library.FilmMeta.from_details(d) for d in details.values()]
        for tmdb_id in not_found:
            library.put_tmdb_miss(conn, f"details:{tmdb_id}", now)
        library.put_tmdb_meta(conn, fetched, now)
        conn.commit()
        metas.update((m.tmdb_id, m) for m in fetched)
    return metas, len(missing)


def build(
    conn: sqlite3.Connection,
    tmdb: Tmdb,
    embedder: Embedder,
    movielens: Path,
    now: str,
    *,
    min_ratings: int = 50,
    max_items: int = 20000,
    k: int = NEIGHBOR_K,
    lam: float = 500.0,
) -> BuildReport:
    inter = load_movielens(movielens, min_ratings=min_ratings, max_items=max_items)
    crowd_idx, crowd_score = ease_neighbors(inter.matrix, lam=lam, k=k)
    crowd = {
        int(inter.tmdb_ids[i]): art.pack_neighbors(inter.tmdb_ids[crowd_idx[i]], crowd_score[i])
        for i in range(len(inter.tmdb_ids))
    }
    log.info("crowd neighbours for %d films", len(crowd))

    known = [r[0] for r in conn.execute("SELECT tmdb_id FROM tmdb_meta").fetchall()]
    catalog = sorted(set(crowd) | set(known))
    metas, fetched = _catalog_metas(conn, tmdb, catalog, now)
    ids = np.array([i for i in catalog if i in metas], dtype=np.int64)
    texts = [film_text(metas[int(i)]) for i in ids]
    vectors = np.vstack([embedder.embed(texts[s:s + EMBED_BATCH]) for s in range(0, len(texts), EMBED_BATCH)])
    content_idx, content_score = top_k_cosine(vectors, vectors, k, exclude_self=True)
    content = {int(ids[i]): art.pack_neighbors(ids[content_idx[i]], content_score[i]) for i in range(len(ids))}
    log.info("content neighbours for %d films (%d fetched from TMDB)", len(content), fetched)

    version = art.create_version(conn, now)
    art.write_neighbors(conn, version, ((i, crowd.get(i), content.get(i)) for i in sorted(set(crowd) | set(content))))
    art.write_embeddings(conn, version, ((int(i), art.pack_vector(v)) for i, v in zip(ids, vectors)))
    art.activate(conn, version)
    return BuildReport(version, len(crowd), len(content), fetched)
