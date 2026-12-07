"""Kata: an honest scikit-learn pipeline. Reference solution."""
from __future__ import annotations

import numpy as np
from sklearn.linear_model import LinearRegression
from sklearn.metrics import mean_squared_error, r2_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler


def make_model() -> Pipeline:
    return Pipeline([("scale", StandardScaler()), ("model", LinearRegression())])


def train_and_evaluate(X: np.ndarray, y: np.ndarray, seed: int = 0) -> dict:
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.25, random_state=seed)
    model = make_model().fit(X_train, y_train)
    pred = model.predict(X_test)
    return {"model": model, "rmse": float(np.sqrt(mean_squared_error(y_test, pred))), "r2": float(r2_score(y_test, pred)),
            "n_train": len(X_train), "n_test": len(X_test)}
