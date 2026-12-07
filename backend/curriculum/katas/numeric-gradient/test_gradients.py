import math

import numpy as np
import pytest
from gradients import derivative, descend, gradient


def test_derivative_of_known_functions():
    assert derivative(lambda x: x**2, 3.0) == pytest.approx(6.0, abs=1e-6)
    assert derivative(math.sin, 0.0) == pytest.approx(1.0, abs=1e-6)
    assert derivative(math.exp, 1.0) == pytest.approx(math.e, abs=1e-6)


def test_gradient_of_a_quadratic_bowl():
    f = lambda v: 3 * v[0] ** 2 + v[0] * v[1] + 2 * v[1] ** 2
    g = gradient(f, np.array([1.0, -2.0]))
    np.testing.assert_allclose(g, [6 * 1 + (-2), 1 + 4 * (-2)], atol=1e-6)


def test_gradient_of_the_mse_loss_matches_the_formula():
    X = np.array([[1.0, 2.0], [3.0, 4.0], [5.0, 7.0]])
    y = np.array([1.0, 2.0, 4.0])
    w = np.array([0.1, -0.3])
    loss = lambda w: float(np.mean((X @ w - y) ** 2))
    analytic = 2 / len(y) * X.T @ (X @ w - y)
    np.testing.assert_allclose(gradient(loss, w), analytic, rtol=1e-5)


def test_gradient_does_not_change_its_input():
    x = np.array([1.0, 2.0, 3.0])
    gradient(lambda v: float((v**2).sum()), x)
    np.testing.assert_array_equal(x, [1.0, 2.0, 3.0])


def test_descend_walks_to_the_minimum():
    f = lambda v: float((v[0] - 3) ** 2 + (v[1] + 1) ** 2)
    path = descend(f, np.array([0.0, 0.0]), lr=0.1, steps=100)
    assert len(path) == 101
    np.testing.assert_allclose(path[0], [0.0, 0.0])
    np.testing.assert_allclose(path[-1], [3.0, -1.0], atol=1e-4)
    losses = [f(p) for p in path]
    assert all(b <= a + 1e-12 for a, b in zip(losses, losses[1:])), "the loss should never go up with this learning rate"
