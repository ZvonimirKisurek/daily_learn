import numpy as np
from plots import fit_line, scatter_with_fit

rng = np.random.default_rng(1)
X = rng.uniform(20, 120, size=60)
Y = 2500 * X + 10000 + rng.normal(0, 5000, size=60)


def test_fit_line_recovers_a_known_line():
    slope, intercept = fit_line([0, 1, 2, 3], [1, 3, 5, 7])
    assert isinstance(slope, float) and isinstance(intercept, float)
    assert abs(slope - 2) < 1e-9 and abs(intercept - 1) < 1e-9


def test_fit_line_on_noisy_data_is_close():
    slope, intercept = fit_line(X, Y)
    assert 2300 < slope < 2700


def test_figure_is_saved_as_png(tmp_path):
    path = tmp_path / "fit.png"
    scatter_with_fit(X, Y, path, "area (m2)", "price (EUR)", "Price vs area")
    assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_figure_has_points_line_and_labels(tmp_path):
    fig = scatter_with_fit(X, Y, tmp_path / "fit.png", "area (m2)", "price (EUR)", "Price vs area")
    ax = fig.axes[0]
    assert len(ax.collections) == 1 and len(ax.collections[0].get_offsets()) == 60  # the scatter
    assert len(ax.lines) == 1  # the fitted line
    assert (ax.get_xlabel(), ax.get_ylabel(), ax.get_title()) == ("area (m2)", "price (EUR)", "Price vs area")


def test_line_follows_the_fit(tmp_path):
    fig = scatter_with_fit(X, Y, tmp_path / "fit.png", "x", "y", "t")
    slope, intercept = fit_line(X, Y)
    xs, ys = fig.axes[0].lines[0].get_data()
    np.testing.assert_allclose(ys, slope * np.asarray(xs) + intercept)
