"""Kata: NumPy without loops. Replace each `raise NotImplementedError`. No for/while loops allowed in this file."""
from __future__ import annotations

import numpy as np


def standardize(X: np.ndarray) -> np.ndarray:
    """Each column to mean 0, std 1 (ddof=0); constant columns become zeros."""
    raise NotImplementedError


def clip_outliers(X: np.ndarray, z: float = 3.0) -> np.ndarray:
    """Clip each value into [mean - z*std, mean + z*std] of its column."""
    raise NotImplementedError


def pairwise_sq_distances(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """(n, d) and (m, d) -> (n, m) squared Euclidean distances."""
    raise NotImplementedError
