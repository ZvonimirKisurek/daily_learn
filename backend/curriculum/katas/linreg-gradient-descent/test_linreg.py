import numpy as np
import pytest
from linreg import fit_closed_form, fit_gd, gradients, mse, predict

rng = np.random.default_rng(42)
X = rng.normal(size=(200, 3))
TRUE_W, TRUE_B = np.array([2.0, -1.0, 0.5]), 3.0
y = X @ TRUE_W + TRUE_B + rng.normal(0, 0.1, size=200)


def test_predict_and_mse():
    Xs = np.array([[1.0, 2.0], [3.0, 4.0]])
    np.testing.assert_allclose(predict(Xs, np.array([1.0, -1.0]), 0.5), [-0.5, -0.5])
    assert mse(np.array([1.0, 2.0, 3.0]), np.array([1.0, 2.0, 5.0])) == pytest.approx(4 / 3)
    assert isinstance(mse(np.array([1.0]), np.array([2.0])), float)


def test_gradients_match_a_numerical_check():
    w, b, eps = np.array([0.3, -0.2, 0.1]), 0.7, 1e-6
    dw, db = gradients(X, y, w, b)
    for i in range(3):
        e = np.zeros(3)
        e[i] = eps
        num = (mse(y, predict(X, w + e, b)) - mse(y, predict(X, w - e, b))) / (2 * eps)
        assert dw[i] == pytest.approx(num, rel=1e-4)
    num_b = (mse(y, predict(X, w, b + eps)) - mse(y, predict(X, w, b - eps))) / (2 * eps)
    assert db == pytest.approx(num_b, rel=1e-4)


def test_fit_gd_learns_the_true_line():
    w, b, history = fit_gd(X, y, lr=0.1, epochs=500)
    np.testing.assert_allclose(w, TRUE_W, atol=0.05)
    assert b == pytest.approx(TRUE_B, abs=0.05)
    assert len(history) == 500


def test_loss_history_goes_down():
    _, _, history = fit_gd(X, y, lr=0.1, epochs=200)
    assert history[0] == pytest.approx(mse(y, np.zeros_like(y)))
    assert history[-1] < 0.02 < history[0]
    assert all(b <= a + 1e-12 for a, b in zip(history, history[1:]))


def test_gradient_descent_agrees_with_the_closed_form():
    w_gd, b_gd, _ = fit_gd(X, y, lr=0.1, epochs=1000)
    w_cf, b_cf = fit_closed_form(X, y)
    np.testing.assert_allclose(w_gd, w_cf, atol=1e-4)
    assert b_gd == pytest.approx(b_cf, abs=1e-4)
