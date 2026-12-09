"""Kata: mean, spread and the normal distribution. Reported broken: find the bug."""
from __future__ import annotations

import numpy as np


def mean_std(x: np.ndarray, ddof: int = 0) -> tuple[float, float]:
    x = np.asarray(x, dtype=float)
    n = len(x)
    m = x.sum() / n
    var = ((x - m) ** 2).sum() / n
    return float(m), float(np.sqrt(var))


def z_scores(x: np.ndarray) -> np.ndarray:
    m, s = mean_std(x)
    return (np.asarray(x, dtype=float) - m) / s


def normal_pdf(x, mu: float = 0.0, sigma: float = 1.0):
    x = np.asarray(x, dtype=float)
    return np.exp(-((x - mu) ** 2) / (2 * sigma**2)) / (sigma * np.sqrt(2 * np.pi))


def fraction_within(x: np.ndarray, k: float) -> float:
    return float((np.abs(z_scores(x)) <= k).sum() / len(x))
