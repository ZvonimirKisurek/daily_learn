"""Kata: NumPy without loops. Reported broken: find the bug."""
from __future__ import annotations

import numpy as np


def standardize(X: np.ndarray) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    mu = X.mean()
    sd = X.std(axis=0)
    return (X - mu) / np.where(sd == 0, 1.0, sd)


def clip_outliers(X: np.ndarray, z: float = 3.0) -> np.ndarray:
    X = np.asarray(X, dtype=float)
    mu, sd = X.mean(axis=0), X.std(axis=0)
    return np.clip(X, mu - z * sd, mu + z * sd)


def pairwise_sq_distances(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    diff = np.asarray(A, dtype=float)[:, None, :] - np.asarray(B, dtype=float)[None, :, :]
    return (diff ** 2).sum(axis=-1)
