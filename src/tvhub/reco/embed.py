"""Content embeddings: one text per film, bge-small via fastembed, cosine top-k."""

import os
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from ..library import FilmMeta

MODEL = "BAAI/bge-small-en-v1.5"
_CHUNK = 2048


def film_text(meta: FilmMeta) -> str:
    parts = []
    if meta.genres:
        parts.append(", ".join(meta.genres))
    if meta.directors:
        parts.append("Directed by " + ", ".join(name for _, name in meta.directors))
    if meta.keywords:
        parts.append("Keywords: " + ", ".join(name for _, name in meta.keywords[:15]))
    if meta.overview:
        parts.append(meta.overview)
    return ". ".join(parts)


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...


class FastEmbedder:
    def __init__(self) -> None:
        from fastembed import TextEmbedding  # heavy import; only when embedding is needed

        self._model = TextEmbedding(MODEL, cache_dir=os.environ.get("TVHUB_MODEL_DIR"))

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        vectors = np.array(list(self._model.embed(list(texts))), dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.where(norms == 0, 1, norms)


def top_k_rows(scores: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Column indices and values of each row's k largest scores, best first."""
    idx = np.argpartition(scores, -k, axis=1)[:, -k:]
    part = np.take_along_axis(scores, idx, axis=1)
    order = np.argsort(-part, axis=1)
    return np.take_along_axis(idx, order, axis=1), np.take_along_axis(part, order, axis=1)


def top_k_cosine(
    query: np.ndarray, matrix: np.ndarray, k: int, *, exclude_self: bool
) -> tuple[np.ndarray, np.ndarray]:
    k = min(k, matrix.shape[0] - (1 if exclude_self else 0))
    idx_out = np.empty((query.shape[0], k), dtype=np.int64)
    score_out = np.empty((query.shape[0], k), dtype=np.float32)
    for start in range(0, query.shape[0], _CHUNK):
        sims = query[start:start + _CHUNK] @ matrix.T
        if exclude_self:
            rows = np.arange(sims.shape[0])
            sims[rows, rows + start] = -np.inf
        idx_out[start:start + len(sims)], score_out[start:start + len(sims)] = top_k_rows(sims, k)
    return idx_out, score_out
