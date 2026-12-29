"""MovieLens interactions and EASE item-item neighbours (Steck 2019), for the weekly job only."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    import pandas as pd
    from scipy import sparse

MOVIELENS_URL = "https://files.grouplens.org/datasets/movielens/ml-32m.zip"
POSITIVE_RATING = 4.0
NEIGHBOR_K = 50


@dataclass(frozen=True)
class Interactions:
    matrix: sparse.csr_matrix
    tmdb_ids: np.ndarray


def download_movielens(dest: Path) -> Path:
    import httpx

    from ..tls import default_ssl_context

    # httpx trusts certifi's roots: grouplens chains to emSign, missing from some system stores.
    with httpx.stream(
        "GET", MOVIELENS_URL, follow_redirects=True, timeout=120, verify=default_ssl_context(),
    ) as r, dest.open("wb") as f:
        r.raise_for_status()
        for chunk in r.iter_bytes(1 << 20):
            f.write(chunk)
    return dest


def _read(z: zipfile.ZipFile, name: str, **kwargs) -> pd.DataFrame:
    import pandas as pd

    member = next(n for n in z.namelist() if n.endswith(f"/{name}"))
    with z.open(member) as f:
        return pd.read_csv(f, **kwargs)


def load_movielens(
    zip_path: Path, *, min_ratings: int = 50, max_items: int = 20000
) -> Interactions:
    import numpy as np
    from scipy import sparse

    with zipfile.ZipFile(zip_path) as z:
        ratings = _read(
            z, "ratings.csv", usecols=["userId", "movieId", "rating"],
            dtype={"userId": "int32", "movieId": "int32", "rating": "float32"},
        )
        links = _read(z, "links.csv", usecols=["movieId", "tmdbId"]).dropna()
    links = links.astype({"tmdbId": "int64"}).drop_duplicates("tmdbId")
    counts = ratings["movieId"].value_counts()
    keep = counts[counts >= min_ratings].index
    liked = ratings[(ratings["rating"] >= POSITIVE_RATING) & ratings["movieId"].isin(keep)]
    liked = liked.merge(links, on="movieId")
    top = liked["tmdbId"].value_counts().head(max_items).index
    liked = liked[liked["tmdbId"].isin(top)]
    items, cols = np.unique(liked["tmdbId"].to_numpy(), return_inverse=True)
    users, rows = np.unique(liked["userId"].to_numpy(), return_inverse=True)
    matrix = sparse.csr_matrix(
        (np.ones(len(liked), dtype=np.float32), (rows, cols)), shape=(len(users), len(items))
    )
    return Interactions(matrix, items)


def ease_neighbors(matrix: sparse.csr_matrix, *, lam: float = 500.0, k: int = NEIGHBOR_K) -> tuple[np.ndarray, np.ndarray]:
    """Top-k EASE weights per item: row i lists the items i most supports, best first."""
    import numpy as np
    from scipy import linalg

    from .embed import top_k_rows

    # One n×n float32 buffer reused in place: at 20k films each extra copy is 1.6 GB.
    gram = (matrix.T @ matrix).toarray()
    gram[np.diag_indices_from(gram)] += lam
    b = linalg.inv(gram, overwrite_a=True, check_finite=False)
    del gram
    np.divide(b, -np.diag(b), out=b)
    np.fill_diagonal(b, -np.inf)
    return top_k_rows(b, min(k, b.shape[1] - 1))
