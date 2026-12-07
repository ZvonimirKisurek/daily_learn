"""Kata: plot the data and the trend line. Reference solution."""
from __future__ import annotations

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def fit_line(x, y) -> tuple[float, float]:
    slope, intercept = np.polyfit(np.asarray(x, dtype=float), np.asarray(y, dtype=float), 1)
    return float(slope), float(intercept)


def scatter_with_fit(x, y, path, xlabel: str, ylabel: str, title: str):
    slope, intercept = fit_line(x, y)
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.scatter(x, y, s=12, alpha=0.7)
    xs = np.array([np.min(x), np.max(x)], dtype=float)
    ax.plot(xs, slope * xs + intercept, color="red")
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_title(title)
    fig.savefig(path)
    plt.close(fig)
    return fig
