"""Kata: derivatives by finite differences, and gradient descent. Reported broken: find the bug."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np


def derivative(f: Callable[[float], float], x: float, h: float = 1e-5) -> float:
    return (f(x + h) - f(x - h)) / (2 * h)


def gradient(f: Callable[[np.ndarray], float], x: np.ndarray, h: float = 1e-5) -> np.ndarray:
    x = np.asarray(x, dtype=float)
    g = np.zeros_like(x)
    for i in range(len(x)):
        xp, xm = x, x.copy()
        xp[i] += h
        xm[i] -= h
        g[i] = (f(xp) - f(xm)) / (2 * h)
    return g


def descend(f: Callable[[np.ndarray], float], x0: np.ndarray, lr: float = 0.1, steps: int = 100) -> list[np.ndarray]:
    path = [np.array(x0, dtype=float)]
    for _ in range(steps):
        path.append(path[-1] - lr * gradient(f, path[-1]))
    return path
