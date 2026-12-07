import numpy as np
import pytest
from pipeline import make_model, train_and_evaluate
from sklearn.linear_model import LinearRegression
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

rng = np.random.default_rng(0)
# Features on very different scales: area in m2, rooms, distance to the centre in metres.
X = np.column_stack([rng.uniform(25, 150, 400), rng.integers(1, 6, 400), rng.uniform(100, 15000, 400)])
y = 2500 * X[:, 0] + 8000 * X[:, 1] - 4 * X[:, 2] + 20000 + rng.normal(0, 10000, 400)


def test_make_model_has_the_two_named_steps_unfitted():
    m = make_model()
    assert isinstance(m, Pipeline)
    assert list(m.named_steps) == ["scale", "model"]
    assert isinstance(m.named_steps["scale"], StandardScaler) and isinstance(m.named_steps["model"], LinearRegression)
    assert not hasattr(m.named_steps["scale"], "mean_"), "make_model must return an unfitted pipeline"


def test_result_keys_and_split_sizes():
    r = train_and_evaluate(X, y, seed=0)
    assert set(r) == {"model", "rmse", "r2", "n_train", "n_test"}
    assert (r["n_train"], r["n_test"]) == (300, 100)
    assert isinstance(r["rmse"], float) and isinstance(r["r2"], float)


def test_model_is_good_on_held_out_data():
    r = train_and_evaluate(X, y, seed=0)
    assert r["r2"] > 0.9
    assert 7000 < r["rmse"] < 13000  # close to the noise level (10000): the line is learned, nothing memorised


def test_scaler_was_fitted_on_the_training_split_only():
    r = train_and_evaluate(X, y, seed=1)
    X_train, _, _, _ = train_test_split(X, y, test_size=0.25, random_state=1)
    np.testing.assert_allclose(r["model"].named_steps["scale"].mean_, X_train.mean(axis=0))
    assert not np.allclose(r["model"].named_steps["scale"].mean_, X.mean(axis=0))


def test_metrics_match_a_manual_computation():
    r = train_and_evaluate(X, y, seed=2)
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.25, random_state=2)
    pred = r["model"].predict(X_test)
    assert r["rmse"] == pytest.approx(float(np.sqrt(np.mean((y_test - pred) ** 2))))
    assert r["r2"] == pytest.approx(1 - np.sum((y_test - pred) ** 2) / np.sum((y_test - y_test.mean()) ** 2))
