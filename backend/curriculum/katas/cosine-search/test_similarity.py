import numpy as np
import pytest
from similarity import cosine, cosine_matrix, normalize_rows, top_k


def test_cosine_known_values():
    assert cosine(np.array([1.0, 0.0]), np.array([0.0, 2.0])) == pytest.approx(0.0)
    assert cosine(np.array([1.0, 1.0]), np.array([3.0, 3.0])) == pytest.approx(1.0)
    assert cosine(np.array([1.0, 2.0]), np.array([-1.0, -2.0])) == pytest.approx(-1.0)
    assert cosine(np.array([1.0, 2.0, 3.0]), np.array([4.0, 5.0, 6.0])) == pytest.approx(0.9746318, abs=1e-6)
    assert isinstance(cosine(np.array([1.0, 2.0]), np.array([2.0, 1.0])), float)


def test_cosine_rejects_bad_input():
    with pytest.raises(ValueError):
        cosine(np.array([1.0, 2.0]), np.array([1.0, 2.0, 3.0]))
    with pytest.raises(ValueError):
        cosine(np.array([0.0, 0.0]), np.array([1.0, 2.0]))


def test_normalize_rows_gives_unit_rows_and_keeps_zero_rows():
    N = normalize_rows(np.array([[3.0, 4.0], [0.0, 0.0], [0.0, -2.0]]))
    np.testing.assert_allclose(N, [[0.6, 0.8], [0.0, 0.0], [0.0, -1.0]])


def test_cosine_matrix_matches_pairwise_cosine():
    rng = np.random.default_rng(3)
    Q, D = rng.normal(size=(4, 8)), rng.normal(size=(6, 8))
    M = cosine_matrix(Q, D)
    assert M.shape == (4, 6)
    for i in range(4):
        for j in range(6):
            assert M[i, j] == pytest.approx(cosine(Q[i], D[j]))


def test_top_k_finds_the_nearest_documents():
    docs = np.array([[1.0, 0.0, 0.0],   # 0: about cats
                     [0.0, 1.0, 0.0],   # 1: about finance
                     [0.9, 0.1, 0.0],   # 2: mostly cats
                     [0.0, 0.0, 1.0]])  # 3: about rockets
    assert top_k(np.array([1.0, 0.05, 0.0]), docs, 2) == [0, 2]
    assert top_k(np.array([0.0, 0.0, 5.0]), docs, 1) == [3]


def test_top_k_breaks_ties_by_lower_index_and_returns_ints():
    docs = np.array([[1.0, 0.0], [2.0, 0.0], [0.0, 1.0]])
    result = top_k(np.array([1.0, 0.0]), docs, 3)
    assert result == [0, 1, 2]
    assert all(type(i) is int for i in result)
