"""Kata: an honest scikit-learn pipeline. Replace each `raise NotImplementedError`."""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LinearRegression  # noqa: F401
from sklearn.metrics import mean_squared_error, r2_score  # noqa: F401
from sklearn.model_selection import train_test_split  # noqa: F401
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler  # noqa: F401


def make_model() -> Pipeline:
    """Unfitted Pipeline: "scale" (StandardScaler) then "model" (LinearRegression)."""
    raise NotImplementedError


def train_and_evaluate(X: np.ndarray, y: np.ndarray, seed: int = 0) -> dict:
    """Split 75/25 with random_state=seed, fit on train only; return model, rmse, r2, n_train, n_test."""
    raise NotImplementedError
