"""Kata: linear regression from scratch. Reported broken: find the bug."""
from __future__ import annotations

import numpy as np


def predict(X: np.ndarray, w: np.ndarray, b: float) -> np.ndarray:
    return X @ w + b


def mse(y: np.ndarray, yhat: np.ndarray) -> float:
    return float(np.mean((np.asarray(y) - np.asarray(yhat)) ** 2))


def gradients(X: np.ndarray, y: np.ndarray, w: np.ndarray, b: float) -> tuple[np.ndarray, float]:
    err = y - predict(X, w, b)
    return 2 * X.T @ err / len(y), float(2 * err.mean())


def fit_gd(X: np.ndarray, y: np.ndarray, lr: float = 0.1, epochs: int = 500) -> tuple[np.ndarray, float, list[float]]:
    w, b = np.zeros(X.shape[1]), 0.0
    history: list[float] = []
    for _ in range(epochs):
        history.append(mse(y, predict(X, w, b)))
        dw, db = gradients(X, y, w, b)
        w = w - lr * dw
        b = b - lr * db
    return w, b, history


def fit_closed_form(X: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, float]:
    A = np.column_stack([X, np.ones(len(X))])
    coef = np.linalg.lstsq(A, y, rcond=None)[0]
    return coef[:-1], float(coef[-1])
