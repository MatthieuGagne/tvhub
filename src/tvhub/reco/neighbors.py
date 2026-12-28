"""Service-side neighbour lookup: stored artifacts first, on-demand embedding for unknown films."""

import logging
import sqlite3
import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass

import numpy as np

from ..library import FilmMeta
from ..tmdb import Tmdb, TmdbError
from . import artifacts as art
from .ease import NEIGHBOR_K
from .embed import Embedder, film_text, top_k_cosine

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class NeighborSet:
    crowd: list[tuple[int, float]]
    content: list[tuple[int, float]]


class Neighbors:
    def __init__(
        self,
        db: Callable[[], AbstractContextManager[sqlite3.Connection]],
        tmdb: Tmdb,
        embedder: Callable[[], Embedder],
    ) -> None:
        self._db = db
        self._tmdb = tmdb
        self._embedder_factory = embedder
        self._embedder: Embedder | None = None
        self._lock = threading.Lock()
        self._matrix: tuple[int, np.ndarray, np.ndarray] | None = None

    def for_film(self, tmdb_id: int, conn: sqlite3.Connection | None = None) -> NeighborSet:
        if conn is not None:
            return self._for_film(conn, tmdb_id)
        with self._db() as session:
            return self._for_film(session, tmdb_id)

    def _for_film(self, conn: sqlite3.Connection, tmdb_id: int) -> NeighborSet:
        row = conn.execute(
            "SELECT a.version, n.crowd, n.content FROM reco_active a "
            "LEFT JOIN film_neighbor n ON n.version = a.version AND n.tmdb_id = ? "
            "WHERE a.id = 1",
            (tmdb_id,),
        ).fetchone()
        if row is None:
            return NeighborSet([], [])
        version = int(row["version"])
        crowd = art.unpack_neighbors(row["crowd"])
        content = art.unpack_neighbors(row["content"])
        if not crowd:
            crowd = self._tmdb_crowd(tmdb_id)
        if not content:
            content = self._on_demand_content(tmdb_id, version)
        return NeighborSet(crowd, content)

    def _tmdb_crowd(self, tmdb_id: int) -> list[tuple[int, float]]:
        try:
            recs = self._tmdb.recommendations(tmdb_id, 1)
        except TmdbError as e:
            log.warning("TMDB recommendations %s skipped: %s", tmdb_id, e)
            return []
        n = len(recs)
        return [(m.tmdb_id, 1.0 - rank / n) for rank, m in enumerate(recs)]

    def _embedder_or_none(self) -> Embedder | None:
        if self._embedder is None:
            try:
                self._embedder = self._embedder_factory()
            except Exception as e:  # model download/load failure: serve stored neighbours only
                log.warning("embedder unavailable: %s", e)
                return None
        return self._embedder

    def _embeddings(self, conn: sqlite3.Connection, version: int) -> tuple[np.ndarray, np.ndarray]:
        if self._matrix is None or self._matrix[0] != version:
            ids, matrix = art.all_embeddings(conn)
            self._matrix = (version, ids, matrix)
        return self._matrix[1], self._matrix[2]

    def _on_demand_content(self, tmdb_id: int, version: int) -> list[tuple[int, float]]:
        embedder = self._embedder_or_none()
        if embedder is None:
            return []
        try:
            meta = FilmMeta.from_details(self._tmdb.details(tmdb_id))
        except TmdbError as e:
            log.warning("TMDB details %s skipped: %s", tmdb_id, e)
            return []
        with self._lock:
            try:
                vector = embedder.embed([film_text(meta)])
            except Exception as e:  # embedder failure: serve stored neighbours only
                log.warning("embedding %s skipped: %s", tmdb_id, e)
                return []
            with self._db() as conn:
                all_ids, all_matrix = self._embeddings(conn, version)
                keep = all_ids != tmdb_id
                ids, matrix = all_ids[keep], all_matrix[keep]
                if len(ids) == 0:
                    return []
                idx, score = top_k_cosine(vector, matrix, NEIGHBOR_K, exclude_self=False)
                neighbor_ids = ids[idx[0]]
                art.put_content_neighbors(
                    conn, version, tmdb_id, art.pack_neighbors(neighbor_ids, score[0]), art.pack_vector(vector[0])
                )
            # Keep the cache in step with the stored vector instead of re-reading every embedding.
            self._matrix = (version, np.append(all_ids[keep], tmdb_id), np.vstack([matrix, vector]))
        return [(int(i), float(s)) for i, s in zip(neighbor_ids, score[0])]
