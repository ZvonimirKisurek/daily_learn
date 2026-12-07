"""Kata: mean, spread and the normal distribution. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import numpy as np


def mean_std(x: np.ndarray, ddof: int = 0) -> tuple[float, float]:
    """(mean, std) from the formulas, without np.mean / np.std / np.var."""
    raise NotImplementedError


def z_scores(x: np.ndarray) -> np.ndarray:
    """(x - mean) / std, population std."""
    raise NotImplementedError


def normal_pdf(x, mu: float = 0.0, sigma: float = 1.0):
    """Normal density, element-wise."""
    raise NotImplementedError


def fraction_within(x: np.ndarray, k: float) -> float:
    """Fraction of values with |z| <= k."""
    raise NotImplementedError
