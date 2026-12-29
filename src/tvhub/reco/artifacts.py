"""v3 recommendation artifacts stored in the database: packed neighbour lists and film embeddings."""

import json
import sqlite3
from collections.abc import Iterable, Mapping, Sequence

import numpy as np

NEIGHBOR = np.dtype([("id", "<i4"), ("score", "<f2")])
DIMS = 384
_CHUNK = 1000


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


def _insert(conn: sqlite3.Connection, sql: str, width: int, rows: Iterable[tuple]) -> None:
    batch: list[tuple] = []

    def flush() -> None:
        if batch:
            values = ", ".join(["(" + ", ".join(["?"] * width) + ")"] * len(batch))
            conn.execute(sql.format(rows=values), [v for row in batch for v in row])
            batch.clear()

    for row in rows:
        batch.append(row)
        if len(batch) >= _CHUNK:
            flush()
    flush()


def _sync(
    conn: sqlite3.Connection,
    table: str,
    sql: str,
    width: int,
    changed: Iterable[tuple],
    removed: list[int],
) -> None:
    _insert(conn, sql, width, changed)
    for start in range(0, len(removed), _CHUNK):
        chunk = removed[start:start + _CHUNK]
        placeholders = ", ".join(["?"] * len(chunk))
        conn.execute(f"DELETE FROM {table} WHERE tmdb_id IN ({placeholders})", chunk)


def _new_version(conn: sqlite3.Connection, now: str) -> int:
    cur = conn.execute("INSERT INTO reco_version (created_at) VALUES (?)", (now,))
    version = int(cur.lastrowid)
    conn.execute(
        "INSERT INTO reco_active (id, version) VALUES (1, ?) ON CONFLICT(id) DO UPDATE SET version = excluded.version",
        (version,),
    )
    return version


def apply(
    conn: sqlite3.Connection,
    neighbors: Iterable[tuple[int, bytes | None, bytes | None]],
    embeddings: Iterable[tuple[int, bytes]],
    now: str,
) -> int:
    """Write only changed rows and bump the active version when anything changed.

    One transaction, so readers see the old complete set until the commit.
    """
    conn.commit()
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        new_neighbors = {int(i): (crowd, content) for i, crowd, content in neighbors}
        new_embeddings = {int(i): vector for i, vector in embeddings}
        old_neighbors = {
            int(r[0]): (r[1], r[2])
            for r in conn.execute("SELECT tmdb_id, crowd, content FROM film_neighbor").fetchall()
        }
        old_embeddings = {
            int(r[0]): r[1]
            for r in conn.execute("SELECT tmdb_id, vector FROM film_embedding").fetchall()
        }

        changed_neighbors = [
            (i, crowd, content)
            for i, (crowd, content) in new_neighbors.items()
            if old_neighbors.get(i) != (crowd, content)
        ]
        changed_embeddings = [
            (i, vector) for i, vector in new_embeddings.items() if old_embeddings.get(i) != vector
        ]
        removed_neighbors = sorted(old_neighbors.keys() - new_neighbors.keys())
        removed_embeddings = sorted(old_embeddings.keys() - new_embeddings.keys())
        changed = bool(changed_neighbors or changed_embeddings or removed_neighbors or removed_embeddings)
        current = active_version(conn)
        version = _new_version(conn, now) if changed or current is None else current
        _sync(
            conn,
            "film_neighbor",
            "INSERT OR REPLACE INTO film_neighbor (tmdb_id, crowd, content) VALUES {rows}",
            3,
            changed_neighbors,
            removed_neighbors,
        )
        _sync(
            conn,
            "film_embedding",
            "INSERT OR REPLACE INTO film_embedding (tmdb_id, vector) VALUES {rows}",
            2,
            changed_embeddings,
            removed_embeddings,
        )
        return version


def active_version(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT version FROM reco_active WHERE id = 1").fetchone()
    return int(row[0]) if row else None


def put_model(conn: sqlite3.Connection, version: int, model: str, metrics: dict, now: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO ranker_model (version, model, metrics, created_at) VALUES (?, ?, ?, ?)",
        (version, model, json.dumps(metrics), now),
    )
    conn.commit()


def active_model(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT version, model, metrics, created_at FROM ranker_model ORDER BY version DESC LIMIT 1"
    ).fetchone()


def latest_model_version(conn: sqlite3.Connection) -> int | None:
    """Active model version without fetching the model text."""
    row = conn.execute("SELECT version FROM ranker_model ORDER BY version DESC LIMIT 1").fetchone()
    return int(row[0]) if row else None


def model_text(conn: sqlite3.Connection, version: int) -> str | None:
    row = conn.execute("SELECT model FROM ranker_model WHERE version = ?", (version,)).fetchone()
    return row["model"] if row else None


def crowd_catalog(conn: sqlite3.Connection) -> list[int]:
    """Films with crowd neighbours, sorted: the frozen MovieLens catalog."""
    rows = conn.execute(
        "SELECT tmdb_id FROM film_neighbor WHERE crowd IS NOT NULL ORDER BY tmdb_id"
    ).fetchall()
    return [r[0] for r in rows]


def neighbors(conn: sqlite3.Connection, tmdb_id: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]]] | None:
    row = conn.execute("SELECT crowd, content FROM film_neighbor WHERE tmdb_id = ?", (tmdb_id,)).fetchone()
    if row is None:
        return None
    return unpack_neighbors(row[0]), unpack_neighbors(row[1])


def neighbors_many(
    conn: sqlite3.Connection, ids: Sequence[int]
) -> dict[int, tuple[list[tuple[int, float]], list[tuple[int, float]]]]:
    """Neighbours for many films in chunked IN queries (one round trip per chunk, not per film)."""
    return {
        row[0]: (unpack_neighbors(row[1]), unpack_neighbors(row[2]))
        for row in _select_in(conn, "SELECT tmdb_id, crowd, content FROM film_neighbor WHERE tmdb_id IN ({ids})", ids)
    }


def _select_in(conn: sqlite3.Connection, sql: str, ids: Iterable[int]) -> Iterable[tuple]:
    """Rows of `sql` (with an `{ids}` placeholder) for the distinct ids, one query per chunk."""
    wanted = list(dict.fromkeys(ids))
    for start in range(0, len(wanted), _CHUNK):
        chunk = wanted[start:start + _CHUNK]
        yield from conn.execute(sql.format(ids=", ".join("?" * len(chunk))), chunk).fetchall()


def put_content_neighbors(conn: sqlite3.Connection, tmdb_id: int, content: bytes, vector: bytes) -> None:
    conn.execute(
        "INSERT INTO film_neighbor (tmdb_id, crowd, content) VALUES (?, NULL, ?) "
        "ON CONFLICT(tmdb_id) DO UPDATE SET content = excluded.content",
        (tmdb_id, content),
    )
    conn.execute(
        "INSERT OR REPLACE INTO film_embedding (tmdb_id, vector) VALUES (?, ?)",
        (tmdb_id, vector),
    )
    conn.commit()


def all_embeddings(conn: sqlite3.Connection) -> tuple[np.ndarray, np.ndarray]:
    rows = conn.execute("SELECT tmdb_id, vector FROM film_embedding").fetchall()
    ids = np.array([r[0] for r in rows], dtype=np.int64)
    matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f2").reshape(-1, DIMS).astype(np.float32)
    return ids, matrix


def get_embeddings(conn: sqlite3.Connection, ids: Iterable[int]) -> dict[int, np.ndarray]:
    """Stored film vectors for the requested ids, in chunked IN queries."""
    return {
        row[0]: unpack_vector(row[1])
        for row in _select_in(conn, "SELECT tmdb_id, vector FROM film_embedding WHERE tmdb_id IN ({ids})", ids)
    }


def put_embeddings(conn: sqlite3.Connection, items: Mapping[int, np.ndarray]) -> None:
    """Save film vectors (tmdb_id -> float32 array), replacing any existing rows."""
    _insert(
        conn,
        "INSERT OR REPLACE INTO film_embedding (tmdb_id, vector) VALUES {rows}",
        2,
        ((tmdb_id, pack_vector(vector)) for tmdb_id, vector in items.items()),
    )
    conn.commit()
