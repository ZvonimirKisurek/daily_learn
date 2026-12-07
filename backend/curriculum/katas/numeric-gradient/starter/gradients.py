"""Kata: derivatives by finite differences, and gradient descent. Replace each `raise NotImplementedError`."""
from __future__ import annotations

from collections.abc import Callable

import numpy as np


def derivative(f: Callable[[float], float], x: float, h: float = 1e-5) -> float:
    """Central difference (f(x+h) - f(x-h)) / 2h."""
    raise NotImplementedError


def gradient(f: Callable[[np.ndarray], float], x: np.ndarray, h: float = 1e-5) -> np.ndarray:
    """Vector of central-difference partial derivatives; does not change x."""
    raise NotImplementedError


def descend(f: Callable[[np.ndarray], float], x0: np.ndarray, lr: float = 0.1, steps: int = 100) -> list[np.ndarray]:
    """Gradient descent; returns [x0, x1, ..., x_steps]."""
    raise NotImplementedError
