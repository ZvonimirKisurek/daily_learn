"""Kata: cosine similarity and a mini semantic search. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import numpy as np


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    """a.b / (|a||b|); ValueError on different shapes or a zero vector."""
    raise NotImplementedError


def normalize_rows(X: np.ndarray) -> np.ndarray:
    """Every row scaled to length 1; zero rows stay zero."""
    raise NotImplementedError


def cosine_matrix(Q: np.ndarray, D: np.ndarray) -> np.ndarray:
    """(q, d) cosine similarities between every row of Q and every row of D."""
    raise NotImplementedError


def top_k(query: np.ndarray, docs: np.ndarray, k: int) -> list[int]:
    """Indices of the k most similar rows of docs, best first, ties by lower index."""
    raise NotImplementedError
