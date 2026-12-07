"""Kata: linear regression from scratch. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import numpy as np


def predict(X: np.ndarray, w: np.ndarray, b: float) -> np.ndarray:
    raise NotImplementedError


def mse(y: np.ndarray, yhat: np.ndarray) -> float:
    raise NotImplementedError


def gradients(X: np.ndarray, y: np.ndarray, w: np.ndarray, b: float) -> tuple[np.ndarray, float]:
    """(dMSE/dw, dMSE/db)."""
    raise NotImplementedError


def fit_gd(X: np.ndarray, y: np.ndarray, lr: float = 0.1, epochs: int = 500) -> tuple[np.ndarray, float, list[float]]:
    """Full-batch gradient descent from w=0, b=0; history = MSE before each step."""
    raise NotImplementedError


def fit_closed_form(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    """Exact least squares via np.linalg.lstsq with a column of ones."""
    raise NotImplementedError
