"""Kata: plot the data and the trend line. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")  # no screen needed: draw into memory, save to a file
import matplotlib.pyplot as plt  # noqa: F401
import numpy as np  # noqa: F401


def fit_line(x, y) -> tuple[float, float]:
    """(slope, intercept) of the least-squares line."""
    raise NotImplementedError


def scatter_with_fit(x, y, path, xlabel: str, ylabel: str, title: str):
    """Scatter + fitted line + labels + title, saved as PNG to path; returns the Figure."""
    raise NotImplementedError
