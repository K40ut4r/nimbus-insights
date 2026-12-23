import numpy as np
import pytest

from ml.forest import best_split, fit_forest


@pytest.fixture(scope="module")
def xor():
    """Yes when exactly one input is positive: no straight line can separate that."""
    x = np.random.default_rng(0).uniform(-1, 1, (4000, 2))
    return x, ((x[:, 0] > 0) != (x[:, 1] > 0)).astype(float)


def test_learns_what_a_linear_model_cannot(xor):
    x, y = xor
    p = fit_forest(x[:3000], y[:3000], trees=20).probability(x[3000:])
    assert np.mean((p > 0.5) == (y[3000:] == 1)) > 0.95


def test_probabilities_are_calibrated_when_there_is_nothing_to_learn():
    rng = np.random.default_rng(1)
    x, y = rng.normal(size=(5000, 3)), (rng.random(5000) < 0.2).astype(float)
    p = fit_forest(x, y, trees=20).probability(rng.normal(size=(1000, 3)))
    assert ((p >= 0) & (p <= 1)).all() and p.mean() == pytest.approx(0.2, abs=0.03)


def test_same_seed_same_forest(xor):
    x, y = xor
    a, b = (fit_forest(x, y, trees=5, seed=7).probability(x) for _ in range(2))
    np.testing.assert_array_equal(a, b)


def test_best_split_finds_the_boundary():
    binned = np.array([[0, 5], [1, 5], [2, 5], [3, 5]])
    assert best_split(binned, np.array([0.0, 0, 1, 1]), np.array([0, 1]), 1) == (0, 1)


def test_no_split_when_leaves_would_be_too_small_or_pure():
    binned = np.array([[0], [1], [2], [3]])
    assert best_split(binned, np.array([0.0, 0, 1, 1]), np.array([0]), 3) is None
    assert best_split(binned, np.ones(4), np.array([0]), 1) is None


def test_values_outside_the_training_range(xor):
    p = fit_forest(*xor, trees=5).probability(np.array([[-99.0, 99.0], [99.0, 99.0]]))
    assert p[0] > 0.5 > p[1]
