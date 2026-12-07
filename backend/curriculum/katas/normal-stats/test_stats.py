import numpy as np
import pytest
from stats import fraction_within, mean_std, normal_pdf, z_scores

X = np.array([2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0])


def test_mean_std_population():
    m, s = mean_std(X)
    assert (m, s) == (pytest.approx(5.0), pytest.approx(2.0))
    assert isinstance(m, float) and isinstance(s, float)


def test_mean_std_sample_ddof_1_matches_numpy():
    rng = np.random.default_rng(7)
    x = rng.normal(10, 3, size=50)
    m, s = mean_std(x, ddof=1)
    assert m == pytest.approx(np.mean(x)) and s == pytest.approx(np.std(x, ddof=1))


def test_z_scores():
    np.testing.assert_allclose(z_scores(X), [-1.5, -0.5, -0.5, -0.5, 0.0, 0.0, 1.0, 2.0])


def test_normal_pdf_known_values():
    assert normal_pdf(0.0) == pytest.approx(0.3989423, abs=1e-6)
    np.testing.assert_allclose(normal_pdf(np.array([-1.0, 1.0])), [0.2419707, 0.2419707], atol=1e-6)
    assert normal_pdf(5.0, mu=5.0, sigma=2.0) == pytest.approx(0.1994711, abs=1e-6)


def test_68_95_99_7_rule():
    x = np.random.default_rng(0).normal(50, 8, size=200_000)
    assert fraction_within(x, 1) == pytest.approx(0.6827, abs=0.005)
    assert fraction_within(x, 2) == pytest.approx(0.9545, abs=0.005)
    assert fraction_within(x, 3) == pytest.approx(0.9973, abs=0.002)
    assert fraction_within(X, 1) == pytest.approx(6 / 8)
