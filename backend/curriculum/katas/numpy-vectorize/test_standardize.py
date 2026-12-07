import ast
from pathlib import Path

import numpy as np
import standardize as mod
from standardize import clip_outliers, pairwise_sq_distances, standardize


def test_standardize_gives_mean_zero_and_std_one():
    rng = np.random.default_rng(0)
    X = rng.normal(loc=[5.0, -3.0, 100.0], scale=[2.0, 0.5, 30.0], size=(500, 3))
    Z = standardize(X)
    assert Z.shape == X.shape
    np.testing.assert_allclose(Z.mean(axis=0), 0.0, atol=1e-9)
    np.testing.assert_allclose(Z.std(axis=0), 1.0, atol=1e-9)


def test_constant_column_becomes_zeros_not_nan():
    X = np.array([[1, 7.0], [2, 7.0], [3, 7.0]])
    Z = standardize(X)
    assert not np.isnan(Z).any()
    np.testing.assert_allclose(Z[:, 1], 0.0)
    np.testing.assert_allclose(Z[:, 0], [-1.224744871, 0.0, 1.224744871], atol=1e-6)


def test_inputs_are_not_modified():
    X = np.array([[1.0, 2.0], [3.0, 50.0], [5.0, 6.0]])
    before = X.copy()
    standardize(X)
    clip_outliers(X, z=0.5)
    pairwise_sq_distances(X, X)
    np.testing.assert_array_equal(X, before)


def test_clip_outliers_clips_each_column_to_its_own_band():
    X = np.array([[0.0, 10.0], [0.0, 10.0], [0.0, 10.0], [4.0, 50.0]])
    out = clip_outliers(X, z=1.0)
    mu, sd = X.mean(axis=0), X.std(axis=0)
    np.testing.assert_allclose(out, np.clip(X, mu - sd, mu + sd))
    assert out[3, 0] < 4.0 and out[3, 1] < 50.0


def test_pairwise_sq_distances_shape_and_values():
    A = np.array([[0.0, 0.0], [1.0, 1.0]])
    B = np.array([[0.0, 0.0], [3.0, 4.0], [1.0, 0.0]])
    D = pairwise_sq_distances(A, B)
    assert D.shape == (2, 3)
    np.testing.assert_allclose(D, [[0.0, 25.0, 1.0], [2.0, 13.0, 1.0]])


def test_no_python_loops_in_the_module():
    tree = ast.parse(Path(mod.__file__).read_text())
    loops = [type(n).__name__ for n in ast.walk(tree) if isinstance(n, (ast.For, ast.While, ast.comprehension))]
    assert loops == [], f"found Python loops: {loops}. Use array operations instead."
