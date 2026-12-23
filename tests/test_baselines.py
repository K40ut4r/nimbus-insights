import json
from datetime import date

import numpy as np
import pytest

from ml import baselines
from ml.baselines import HORIZONS, MAX_LAG, evaluate, features, fit_ridge, period, shift, to_series
from nimbus.history import HOUR, Row, midnight, write_csv

START, VAL, TEST, END = date(2024, 1, 1), date(2024, 2, 15), date(2024, 3, 1), date(2024, 3, 20)


def make_pairs(forecast_bias=2.0):
    """A clean daily cycle plus a little noise, and a forecast that is right except for its bias."""
    rng = np.random.default_rng(3)
    ts = np.arange(midnight(START), midnight(END), HOUR)
    day = 2 * np.pi * (ts % 86400) / 86400
    temp = 15 + 5 * np.sin(day)
    pres = 1015 + 2 * np.cos(day)
    noise = rng.normal(0, 0.05, (2, len(ts)))
    return [
        (
            Row(int(t), float(a + n), 70.0, float(p + m), 0.0),
            Row(int(t), float(a + forecast_bias), 70.0, float(p + forecast_bias), 0.0),
        )
        for t, a, p, n, m in zip(ts, temp, pres, *noise, strict=True)
    ]


@pytest.fixture(scope="module")
def pairs():
    return make_pairs()


def test_shift_directions():
    x = np.array([1.0, 2.0, 3.0, 4.0])
    np.testing.assert_array_equal(shift(x, 1), [np.nan, 1, 2, 3])
    np.testing.assert_array_equal(shift(x, -1), [2, 3, 4, np.nan])
    np.testing.assert_array_equal(shift(x, 0), x)


def test_missing_hours_become_nan_not_a_shorter_axis(pairs):
    holed = pairs[:10] + pairs[13:50]
    s = to_series(holed)
    assert len(s.ts) == 50 and (np.diff(s.ts) == HOUR).all()
    assert np.isnan(s.actual["temperature"][10:13]).all()
    assert s.actual["temperature"][13] == pairs[13][0].temperature


def test_features_never_look_into_the_future(pairs):
    t = 100
    before = features(to_series(pairs))[: t + 1]
    changed = pairs[: t + 1] + [(Row(a.ts, 99.0, 1.0, 900.0, 50.0), f) for a, f in pairs[t + 1 :]]
    np.testing.assert_array_equal(features(to_series(changed))[: t + 1], before)


def test_features_do_not_use_the_forecast():
    np.testing.assert_array_equal(
        features(to_series(make_pairs(forecast_bias=0))), features(to_series(make_pairs(forecast_bias=9)))
    )


@pytest.mark.parametrize("h", HORIZONS)
def test_periods_share_no_hour(pairs, h):
    s = to_series(pairs)
    train, test = period(s, START, VAL, h), period(s, VAL, TEST, h)
    assert s.ts[train].max() + h * HOUR < midnight(VAL)
    assert s.ts[test].min() - MAX_LAG * HOUR >= midnight(VAL)


def test_ridge_recovers_a_line_and_shrinks_with_alpha():
    rng = np.random.default_rng(0)
    x = np.column_stack([rng.normal(5, 2, 500), rng.normal(0, 9, 500), np.full(500, 3.0)])
    y = 4 + 2 * x[:, 0] - 0.5 * x[:, 1]
    np.testing.assert_allclose(fit_ridge(x, y, 1e-9).predict(x), y, atol=1e-6)
    small, big = fit_ridge(x, y, 1.0), fit_ridge(x, y, 1e6)
    assert np.linalg.norm(big.weights) < 0.01 * np.linalg.norm(small.weights)
    np.testing.assert_allclose(big.predict(x).mean(), y.mean())


def test_ridge_matches_the_textbook_formula_on_one_input():
    x, y = np.array([[-1.0], [1.0]]), np.array([-3.0, 3.0])  # already standardised
    # weight = sum(xy) / (sum(xx) + alpha) = 6 / (2 + 1)
    np.testing.assert_allclose(fit_ridge(x, y, 1.0).weights, [2.0])


def test_scores_on_a_known_problem(pairs):
    results = evaluate(to_series(pairs), START, VAL, TEST, END)
    assert [(r["target"], r["horizon_h"]) for r in results] == [
        (t, h) for t in ("temperature", "pressure") for h in HORIZONS
    ]
    for r in results:
        m = r["models"]
        assert m["persistence"]["skill"] == 0 and m["persistence"]["months_won"] == 0
        assert m["public_forecast"]["mae"] == pytest.approx(2.0, abs=0.02)  # its bias
        assert m["forecast_anchored"]["rmse"] < 0.1  # anchoring removes the bias
        assert m["ridge"]["rmse"] < 0.15 and m["ridge"]["skill"] > 0


def test_changing_the_test_period_does_not_change_the_model(pairs):
    """Persistence on the test hours moves, but Ridge's alpha is chosen before the test starts."""
    cut = next(i for i, (a, _) in enumerate(pairs) if a.ts == midnight(TEST))
    noisy = pairs[:cut] + [
        (Row(a.ts, a.temperature + (i % 5), 70.0, a.pressure, 0.0), f) for i, (a, f) in enumerate(pairs[cut:])
    ]
    one = evaluate(to_series(pairs), START, VAL, TEST, END)
    two = evaluate(to_series(noisy), START, VAL, TEST, END)
    assert [r["alpha"] for r in one] == [r["alpha"] for r in two]
    assert one[0]["models"]["ridge"] != two[0]["models"]["ridge"]


def test_command_writes_the_report(tmp_path, pairs, capsys):
    folder = tmp_path / "1.0000_2.0000"
    write_csv(folder / "archive-2024.csv", [a for a, _ in pairs])
    write_csv(folder / "forecast-2024.csv", [f for _, f in pairs])
    out = tmp_path / "r.json"
    args = ["--data", str(tmp_path), "--lat", "1", "--lon", "2", "--out", str(out)]
    assert baselines.main([*args, "--val-start", str(VAL), "--test-start", str(TEST)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert len(report["results"]) == 6 and "not station readings" in report["truth"]
    assert "| temperature +1 h" in capsys.readouterr().out


def test_command_without_data_explains(tmp_path, capsys):
    assert baselines.main(["--data", str(tmp_path), "--lat", "1", "--lon", "2"]) == 1
    assert "python -m nimbus.history" in capsys.readouterr().err
