import json
from datetime import date

import numpy as np
import pytest

from ml import rain
from ml.baselines import to_series
from ml.rain import (
    alert_scores,
    average_precision,
    best_alert_threshold,
    best_threshold,
    compare_inputs,
    edge_features,
    evaluate,
    f1_gain_interval,
    fit_logistic,
    rain_ahead,
    scores,
    sea_level_pressure,
    tendency3h,
    zambretti,
)
from nimbus.history import HOUR, Row, midnight, write_csv

START, VAL, TEST, END = date(2024, 1, 1), date(2024, 3, 1), date(2024, 4, 1), date(2024, 5, 1)


def make_pairs():
    """Fronts at random times: pressure falls and humidity rises for 6 h, then it rains for 4 h."""
    rng = np.random.default_rng(5)
    ts = np.arange(midnight(START), midnight(END), HOUR)
    p, h, r = (np.full(len(ts), v) for v in (1015.0, 60.0, 0.0))
    for start in range(30, len(ts) - 20, 60):
        start += int(rng.integers(0, 30))
        p[start : start + 6] -= np.arange(1, 7) * 1.0
        p[start + 6 : start + 10] -= 6.0
        h[start : start + 10] += 30
        r[start + 6 : start + 10] = 1.0
    p += rng.normal(0, 0.1, len(ts))
    return [
        (Row(int(t), 15.0, float(b), float(a), float(c)), Row(int(t), 15.0, 60.0, 1015.0, float(c)))
        for t, a, b, c in zip(ts, p, h, r, strict=True)
    ]


@pytest.fixture(scope="module")
def pairs():
    return make_pairs()


@pytest.fixture(scope="module")
def result(pairs):
    return evaluate(to_series(pairs), START, VAL, TEST, END, 44)


def test_tendency_is_the_slope_per_3_hours():
    p = 1010 - 0.5 * np.arange(10.0)
    np.testing.assert_allclose(tendency3h(p)[3:], -1.5)
    assert np.isnan(tendency3h(p)[:3]).all()


def test_tendency_equals_least_squares_on_noisy_data():
    p = np.array([1010.0, 1008.7, 1009.4, 1006.1])
    assert tendency3h(p)[3] == pytest.approx(3 * np.polyfit([-3, -2, -1, 0], p, 1)[0])


def test_edge_features_match_the_firmware(pairs):
    s = to_series(pairs)
    x = edge_features(s)
    # nimbus_core's test: 06:00 local gives sin = 1, cos = 0. Local is UTC+1, so 05:00 UTC.
    at = int(np.flatnonzero(s.ts % 86400 == 5 * HOUR)[3])
    np.testing.assert_allclose(x[at, 2:], [1, 0], atol=1e-9)
    assert x[at, 1] == s.actual["humidity"][at]


def test_probability_matches_the_firmware_example():
    """Same numbers as test_logistic_model_maths in nimbus-station."""
    m = rain.LogisticModel(
        np.array([0.0, 50, 0, 0]), np.array([1.0, 10, 1, 1]), np.array([-1, 0.5, 0, 0]), 0.2
    )
    assert m.probability(np.array([[-2.0, 80.0, 1.0, 0.0]]))[0] == pytest.approx(1 / (1 + np.exp(-3.7)))


@pytest.mark.parametrize(
    ("p_sea", "tend", "expected"),
    # The first five are test_zambretti_rule in nimbus-station
    [
        (1012, -3.5, True),
        (1012, -2.0, True),
        (1028, -2.0, False),
        (995, 0.0, True),
        (1025, 0.5, False),
        (1028, -3.0, True),
        (995, 2.0, False),
        (1010, 0.0, False),
    ],
)
def test_zambretti_matches_the_firmware(p_sea, tend, expected):
    assert zambretti(np.array([p_sea]), np.array([tend]))[0] == expected


def test_sea_level_pressure():
    assert sea_level_pressure(np.array([1000.0]), 0, np.array([15.0]))[0] == 1000
    assert sea_level_pressure(np.array([1000.0]), 100, np.array([15.0]))[0] == pytest.approx(1011.9, abs=0.1)


def test_label_covers_exactly_the_next_three_hours():
    mm = np.array([5.0, 0, 0, 0, 0.1, 0, 0, 0, 0])
    np.testing.assert_array_equal(rain_ahead(mm), [0, 1, 1, 1, 0, 0, np.nan, np.nan, np.nan])


def test_label_is_unknown_when_an_hour_is_missing():
    assert np.isnan(rain_ahead(np.array([0.0, 1.0, np.nan, 0.0, 0.0]))[0])


def test_logistic_recovers_known_coefficients():
    rng = np.random.default_rng(1)
    x = rng.normal(0, 1, (40_000, 2))
    y = (rng.random(len(x)) < rain.sigmoid(-1 + 2 * x[:, 0] - 0.5 * x[:, 1])).astype(float)
    m = fit_logistic(x, y)
    np.testing.assert_allclose(m.coef / m.scale, [2, -0.5], atol=0.06)
    # At the optimum with a free intercept, the mean probability equals the share of rain
    assert m.probability(x).mean() == pytest.approx(y.mean(), abs=1e-6)


def test_logistic_survives_perfectly_separable_data():
    x = np.linspace(-1, 1, 50)[:, None]
    p = fit_logistic(x, (x[:, 0] > 0).astype(float)).probability(x)
    assert np.isfinite(p).all() and p[0] < 0.1 and p[-1] > 0.9


def test_logistic_needs_both_classes():
    with pytest.raises(ValueError, match="both rainy and dry"):
        fit_logistic(np.zeros((5, 1)), np.zeros(5))


def test_scores_by_hand():
    said = np.array([1, 1, 1, 0, 0, 0, 0, 0], bool)
    rained = np.array([1, 1, 0, 1, 1, 0, 0, 0], bool)
    m = scores(said, rained)
    assert m["confusion"] == {"hits": 2, "false_alarms": 1, "misses": 2, "correct_dry": 3}
    assert (m["precision"], m["recall"]) == (pytest.approx(2 / 3), 0.5)
    assert m["f1"] == pytest.approx(4 / 7) and m["false_alarm_rate"] == 0.25


def test_scores_when_nothing_is_predicted():
    m = scores(np.zeros(3, bool), np.array([True, False, False]))
    assert m["precision"] == m["recall"] == m["f1"] == 0


def test_average_precision():
    wet = np.array([True, False, True, False])
    assert average_precision(np.array([0.9, 0.1, 0.8, 0.2]), wet) == 1
    assert average_precision(np.array([0.9, 0.8, 0.7, 0.1]), wet) == pytest.approx((1 + 2 / 3) / 2)
    assert average_precision(np.full(4, 0.5), wet) == 0.5  # ties: the share of rain


def test_best_threshold_separates():
    t = best_threshold(np.array([0.1, 0.2, 0.6, 0.7]), np.array([False, False, True, True]))
    assert 0.2 < t <= 0.6


def test_alert_latch_replays_the_firmware():
    #             fires      quiet, 0.45 is not < 0.4  re-arms  fires again
    p = np.array([0.2, 0.6, 0.7, 0.45, 0.6, 0.39, 0.5, 0.1])
    rained = np.array([0, 1, 1, 0, 0, 0, 0, 1], bool)
    a = alert_scores(p, 0.5, rained)
    assert (a["alerts"], a["right"], a["episodes"], a["caught"]) == (2, 1, 2, 1)
    assert a["f1"] == 0.5


def test_two_alerts_in_one_episode_catch_it_once():
    a = alert_scores(np.array([0.9, 0.1, 0.9, 0.1]), 0.5, np.array([True, True, True, False]))
    assert (a["alerts"], a["right"], a["episodes"], a["caught"]) == (2, 2, 1, 1)


def test_no_alert_scores_zero():
    assert alert_scores(np.zeros(3), 0.5, np.array([False, True, False]))["f1"] == 0


def test_alert_threshold_can_always_re_arm():
    p = np.array([0.05, 0.3, 0.05, 0.3, 0.05])
    assert 0.1 < best_alert_threshold(p, p > 0.1) <= 0.3


def test_gain_interval():
    ts = np.arange(0, 20 * 7 * 24) * HOUR
    wet = np.random.default_rng(2).random(len(ts)) < 0.2
    assert f1_gain_interval(wet, wet, wet, ts) == [0, 0]
    low, high = f1_gain_interval(wet, np.ones(len(ts), bool), wet, ts)
    assert 0 < low <= high


def test_models_beat_the_rule_on_a_learnable_problem(result):
    m = result["models"]
    assert m["edge"]["f1"] > m["zambretti"]["f1"]
    assert m["public_forecast"]["f1"] == 1  # the fake forecast is perfect
    assert sum(m["edge"]["confusion"].values()) == result["test_hours"]
    assert result["edge_model"]["coef"][0] < 0  # falling pressure means rain


def test_test_period_does_not_influence_the_model(pairs, result):
    changed = [(a, f) if a.ts < midnight(TEST) else (Row(a.ts, 30.0, 10.0, 990.0, 1.0), f) for a, f in pairs]
    again = evaluate(to_series(changed), START, VAL, TEST, END, 44)
    assert again["edge_model"] == result["edge_model"]


def test_compare_inputs_ignores_the_test_period(pairs):
    def run(p):
        return compare_inputs(to_series(p), START, date(2024, 2, 1), VAL, TEST)

    result = run(pairs)
    assert result["edge inputs"] > result["without humidity"] > 0
    assert run([(a, f) for a, f in pairs if a.ts < midnight(TEST)]) == result


def test_command_writes_the_report(tmp_path, pairs, capsys):
    folder = tmp_path / "1.0000_2.0000"
    write_csv(folder / "archive-2024.csv", [a for a, _ in pairs])
    write_csv(folder / "forecast-2024.csv", [f for _, f in pairs])
    out = tmp_path / "r.json"
    args = ["--data", str(tmp_path), "--lat", "1", "--lon", "2", "--out", str(out)]
    assert rain.main([*args, "--val-start", str(VAL), "--test-start", str(TEST)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["edge_model"]["features"] == ["tend3h", "rh", "hour_sin", "hour_cos"]
    assert "Zambretti" in capsys.readouterr().out
