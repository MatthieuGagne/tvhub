"""Versioned v3 artifacts in the database: packed neighbour lists and film embeddings."""

import sqlite3
from collections.abc import Iterable

import numpy as np

NEIGHBOR = np.dtype([("id", "<i4"), ("score", "<f2")])
DIMS = 384
_CHUNK = 100


def pack_neighbors(ids: np.ndarray, scores: np.ndarray) -> bytes:
    out = np.empty(len(ids), dtype=NEIGHBOR)
    out["id"] = ids
    out["score"] = scores
    return out.tobytes()


def unpack_neighbors(blob: bytes | None) -> list[tuple[int, float]]:
    if not blob:
        return []
    arr = np.frombuffer(blob, dtype=NEIGHBOR)
    return [(int(i), float(s)) for i, s in zip(arr["id"], arr["score"])]


def pack_vector(v: np.ndarray) -> bytes:
    return v.astype("<f2").tobytes()


def unpack_vector(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f2").astype(np.float32)


def create_version(conn: sqlite3.Connection, now: str) -> int:
    cur = conn.execute("INSERT INTO reco_version (created_at) VALUES (?)", (now,))
    conn.commit()
    return int(cur.lastrowid)


def _insert(conn: sqlite3.Connection, sql: str, width: int, rows: Iterable[tuple]) -> None:
    batch: list[tuple] = []

    def flush() -> None:
        if batch:
            values = ", ".join(["(" + ", ".join(["?"] * width) + ")"] * len(batch))
            conn.execute(sql.format(rows=values), [v for row in batch for v in row])
            conn.commit()
            batch.clear()

    for row in rows:
        batch.append(row)
        if len(batch) >= _CHUNK:
            flush()
    flush()


def write_neighbors(conn: sqlite3.Connection, version: int, rows: Iterable[tuple[int, bytes | None, bytes | None]]) -> None:
    _insert(
        conn,
        "INSERT OR REPLACE INTO film_neighbor (tmdb_id, version, crowd, content) VALUES {rows}",
        4,
        ((tmdb_id, version, crowd, content) for tmdb_id, crowd, content in rows),
    )


def write_embeddings(conn: sqlite3.Connection, version: int, rows: Iterable[tuple[int, bytes]]) -> None:
    _insert(
        conn,
        "INSERT OR REPLACE INTO film_embedding (tmdb_id, version, vector) VALUES {rows}",
        3,
        ((tmdb_id, version, vector) for tmdb_id, vector in rows),
    )


def activate(conn: sqlite3.Connection, version: int) -> None:
    conn.execute(
        "INSERT INTO reco_active (id, version) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET version = excluded.version",
        (version,),
    )
    conn.execute("DELETE FROM film_neighbor WHERE version != ?", (version,))
    conn.execute("DELETE FROM film_embedding WHERE version != ?", (version,))
    conn.commit()


def active_version(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT version FROM reco_active WHERE id = 1").fetchone()
    return int(row[0]) if row else None


def crowd_catalog(conn: sqlite3.Connection) -> list[int]:
    """Films with crowd neighbours in the active version, sorted: the frozen MovieLens catalog."""
    rows = conn.execute(
        "SELECT n.tmdb_id FROM film_neighbor n JOIN reco_active a ON a.version = n.version "
        "WHERE n.crowd IS NOT NULL ORDER BY n.tmdb_id"
    ).fetchall()
    return [r[0] for r in rows]


def neighbors(conn: sqlite3.Connection, tmdb_id: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]] | None:
    row = conn.execute(
        "SELECT n.crowd, n.content FROM film_neighbor n JOIN reco_active a ON a.version = n.version "
        "WHERE n.tmdb_id = ?",
        (tmdb_id,),
    ).fetchone()
    if row is None:
        return None
    return unpack_neighbors(row[0]), unpack_neighbors(row[1])


def put_content_neighbors(
    conn: sqlite3.Connection, version: int, tmdb_id: int, content: bytes, vector: bytes
) -> None:
    conn.execute(
        "INSERT INTO film_neighbor (tmdb_id, version, crowd, content) VALUES (?, ?, NULL, ?) "
        "ON CONFLICT(tmdb_id, version) DO UPDATE SET content = excluded.content",
        (tmdb_id, version, content),
    )
    conn.execute(
        "INSERT OR REPLACE INTO film_embedding (tmdb_id, version, vector) VALUES (?, ?, ?)",
        (tmdb_id, version, vector),
    )
    conn.commit()


def all_embeddings(conn: sqlite3.Connection) -> tuple[np.ndarray, np.ndarray]:
    rows = conn.execute(
        "SELECT e.tmdb_id, e.vector FROM film_embedding e JOIN reco_active a ON a.version = e.version"
    ).fetchall()
    ids = np.array([r[0] for r in rows], dtype=np.int64)
    matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f2").reshape(-1, DIMS).astype(np.float32)
    return ids, matrix
