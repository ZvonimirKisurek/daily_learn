"""Kata: cosine similarity and a mini semantic search. Reported broken: find the bug."""
from __future__ import annotations

import numpy as np


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if a.shape != b.shape:
        raise ValueError(f"shapes differ: {a.shape} vs {b.shape}")
    na, nb = np.linalg.norm(a), np.linalg.norm(b)
    if na == 0 or nb == 0:
        raise ValueError("cosine is undefined for a zero vector")
    return float(a @ b / (na * nb))


def normalize_rows(X: np.ndarray) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    norms = np.linalg.norm(X, axis=0, keepdims=True)
    return X / np.where(norms == 0, 1.0, norms)


def cosine_matrix(Q: np.ndarray, D: np.ndarray) -> np.ndarray:
    return normalize_rows(Q) @ normalize_rows(D).T


def top_k(query: np.ndarray, docs: np.ndarray, k: int) -> list[int]:
    scores = cosine_matrix(np.asarray(query, dtype=float)[None, :], docs)[0]
    return [int(i) for i in np.argsort(-scores, kind="stable")[:k]]
