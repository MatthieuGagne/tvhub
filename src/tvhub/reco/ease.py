"""MovieLens interactions and EASE item-item neighbours (Steck 2019), for the weekly job only."""

import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import sparse


@dataclass(frozen=True)
class Interactions:
    matrix: sparse.csr_matrix
    tmdb_ids: np.ndarray


def _read(z: zipfile.ZipFile, name: str, **kwargs) -> pd.DataFrame:
    member = next(n for n in z.namelist() if n.endswith(f"/{name}"))
    with z.open(member) as f:
        return pd.read_csv(f, **kwargs)


def load_movielens(
    zip_path: Path, *, min_ratings: int = 50, max_items: int = 20000, positive: float = 4.0
) -> Interactions:
    with zipfile.ZipFile(zip_path) as z:
        ratings = _read(
            z, "ratings.csv", usecols=["userId", "movieId", "rating"],
            dtype={"userId": "int32", "movieId": "int32", "rating": "float32"},
        )
        links = _read(z, "links.csv", usecols=["movieId", "tmdbId"]).dropna()
    links = links.astype({"tmdbId": "int64"}).drop_duplicates("tmdbId")
    counts = ratings["movieId"].value_counts()
    keep = counts[counts >= min_ratings].index
    liked = ratings[(ratings["rating"] >= positive) & ratings["movieId"].isin(keep)]
    liked = liked.merge(links, on="movieId")
    top = liked["tmdbId"].value_counts().head(max_items).index
    liked = liked[liked["tmdbId"].isin(top)]
    items, cols = np.unique(liked["tmdbId"].to_numpy(), return_inverse=True)
    users, rows = np.unique(liked["userId"].to_numpy(), return_inverse=True)
    matrix = sparse.csr_matrix(
        (np.ones(len(liked), dtype=np.float32), (rows, cols)), shape=(len(users), len(items))
    )
    return Interactions(matrix, items)


def ease_neighbors(matrix: sparse.csr_matrix, *, lam: float = 500.0, k: int = 50) -> tuple[np.ndarray, np.ndarray]:
    """Top-k EASE weights per item: row i lists the items i most supports, best first."""
    gram = (matrix.T @ matrix).toarray().astype(np.float32)
    gram[np.diag_indices_from(gram)] += lam
    p = np.linalg.inv(gram)
    del gram
    b = p / (-np.diag(p))
    del p
    np.fill_diagonal(b, -np.inf)
    k = min(k, b.shape[1] - 1)
    idx = np.argpartition(-b, k, axis=1)[:, :k]
    part = np.take_along_axis(b, idx, axis=1)
    order = np.argsort(-part, axis=1)
    return np.take_along_axis(idx, order, axis=1), np.take_along_axis(part, order, axis=1).astype(np.float32)
