"""Will it rain in the next 3 hours? A logistic regression against the classic barometer rule.

    python -m ml.rain --lat 33.5731 --lon -7.5898

"Rain" means at least 0.1 mm in one of the hours (t, t+1], (t+1, t+2], (t+2, t+3].

- already raining:  it rains in the next 3 h if it rained in the last one
- zambretti:        the rule in Aya's firmware (nimbus_core/edge.cpp), the baseline to beat
- edge:             logistic regression on the 4 inputs the ESP32 has: 3 h pressure tendency,
                    humidity, sine and cosine of the local hour
- server:           logistic regression on everything measured in the last 24 h (runs on the Pi)
- *_forest:         a random forest on the same inputs, to see if a non-linear model gets more
- public forecast:  Open-Meteo announced rain in those hours. Its archive can contain runs made
                    after t, so it is flattered, and it is never an input to our models

Same honest split as ml.baselines: fit on the training years, choose the decision threshold on
the validation year, score once on the test year. Rain is rare, so accuracy is not reported:
always answering "dry" would look excellent.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from ml.baselines import Series, features, period, shift, to_series
from ml.forest import fit_forest
from nimbus.history import HOUR, load_pairs

WINDOW_H = 3
WET_MM = 0.1
# These two must match the firmware: TZ_INFO "<+01>-1" and the order of nimbus::edgeFeatures
UTC_OFFSET_H = 1
EDGE_FEATURES = ("tend3h", "rh", "hour_sin", "hour_cos")
L2 = 1.0
# nimbus::updateForecastLatch: after an alert, stay quiet until p < threshold - 0.1
HYSTERESIS = 0.1


def tendency3h(p: np.ndarray) -> np.ndarray:
    """hPa per 3 h: least-squares slope over t-3 h .. t, like nimbus::tendency3h."""
    slope_per_h = (1.5 * p + 0.5 * shift(p, 1) - 0.5 * shift(p, 2) - 1.5 * shift(p, 3)) / 5
    return 3 * slope_per_h


def edge_features(s: Series) -> np.ndarray:
    angle = 2 * np.pi * ((s.ts / HOUR + UTC_OFFSET_H) % 24) / 24
    return np.column_stack(
        [tendency3h(s.actual["pressure"]), s.actual["humidity"], np.sin(angle), np.cos(angle)]
    )


def sea_level_pressure(p: np.ndarray, altitude_m: float, t: np.ndarray) -> np.ndarray:
    lapse = 0.0065 * altitude_m
    return p * (1 - lapse / (t + lapse + 273.15)) ** -5.257


def zambretti(p_sea: np.ndarray, tend: np.ndarray) -> np.ndarray:
    """nimbus::zambrettiRule: falling fast, falling from below 1020 hPa, or low and steady."""
    return (
        (tend <= -3.0) | ((tend <= -1.6) & (p_sea < 1020)) | ((tend > -1.6) & (tend < 1.6) & (p_sea < 1000))
    )


def rain_ahead(precipitation: np.ndarray) -> np.ndarray:
    """1.0 if any of the next 3 hours is wet, 0.0 if all are dry, NaN if one is unknown."""
    ahead = np.column_stack([shift(precipitation, -h) for h in range(1, WINDOW_H + 1)])
    return np.where(np.isfinite(ahead).all(axis=1), (ahead >= WET_MM).any(axis=1), np.nan)


@dataclass(frozen=True)
class LogisticModel:
    mean: np.ndarray
    scale: np.ndarray
    coef: np.ndarray
    intercept: float

    def probability(self, x: np.ndarray) -> np.ndarray:
        return sigmoid((x - self.mean) / self.scale @ self.coef + self.intercept)


def sigmoid(z: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(z, -500, 500)))


def log_loss(design: np.ndarray, y: np.ndarray, w: np.ndarray, penalty: np.ndarray) -> float:
    z = design @ w
    return float(np.sum(np.logaddexp(0, z) - y * z) + 0.5 * np.sum(penalty * w**2))


def fit_logistic(x: np.ndarray, y: np.ndarray, l2: float = L2) -> LogisticModel:
    """Newton's method on the L2-penalised log-loss (the intercept is not penalised)."""
    if y.min() == y.max():
        raise ValueError("the training period needs both rainy and dry hours")
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale = np.where(scale > 0, scale, 1.0)
    design = np.column_stack([(x - mean) / scale, np.ones(len(x))])
    penalty = np.append(np.full(x.shape[1], l2), 0.0)
    w = np.zeros(design.shape[1])
    loss = log_loss(design, y, w, penalty)
    for _ in range(100):
        p = sigmoid(design @ w)
        gradient = design.T @ (p - y) + penalty * w
        hessian = (design * (p * (1 - p))[:, None]).T @ design + np.diag(penalty)
        step = np.linalg.solve(hessian + 1e-9 * np.eye(len(w)), gradient)
        size = 1.0  # halve the step until the loss goes down: plain Newton can overshoot
        while (new_loss := log_loss(design, y, w - size * step, penalty)) > loss and size > 1e-6:
            size /= 2
        w, loss = w - size * step, new_loss
        if np.max(np.abs(size * step)) < 1e-8:
            return LogisticModel(mean, scale, w[:-1], float(w[-1]))
    raise RuntimeError("logistic regression did not converge")


def confusion(said: np.ndarray, rained: np.ndarray) -> dict[str, int]:
    return {
        "hits": int(np.sum(said & rained)),
        "false_alarms": int(np.sum(said & ~rained)),
        "misses": int(np.sum(~said & rained)),
        "correct_dry": int(np.sum(~said & ~rained)),
    }


def f1(said: np.ndarray, rained: np.ndarray) -> float:
    total = said.sum() + rained.sum()
    return float(2 * np.sum(said & rained) / total) if total else 0.0


def scores(said: np.ndarray, rained: np.ndarray) -> dict:
    c = confusion(said, rained)
    alarms, wet, dry = said.sum(), rained.sum(), (~rained).sum()
    return {
        "precision": float(c["hits"] / alarms) if alarms else 0.0,
        "recall": float(c["hits"] / wet) if wet else 0.0,
        "f1": f1(said, rained),
        "false_alarm_rate": float(c["false_alarms"] / dry) if dry else 0.0,
        "confusion": c,
    }


def average_precision(p: np.ndarray, rained: np.ndarray) -> float:
    """Area under the precision-recall curve. A model that knows nothing scores the share of rain."""
    order = np.argsort(-p, kind="stable")
    p, hit = p[order], rained[order]
    last_of_tie = np.append(p[1:] != p[:-1], True)
    hits = np.cumsum(hit)[last_of_tie]
    precision = hits / (np.flatnonzero(last_of_tie) + 1)
    return float(np.sum(np.diff(hits, prepend=0) * precision) / hit.sum())


def best_threshold(p: np.ndarray, rained: np.ndarray) -> float:
    grid = np.round(np.arange(0.02, 0.99, 0.01), 2)
    return float(max(grid, key=lambda t: f1(p >= t, rained)))


def alert_scores(p: np.ndarray, threshold: float, rained: np.ndarray) -> dict:
    """Replay the firmware's alert latch hour by hour. An alert is right if rain follows within 3 h;
    a rain episode (consecutive hours with rain ahead) is caught if a right alert falls in it."""
    alerts, fired = [], False
    for i, value in enumerate(p.tolist()):
        if not fired and value >= threshold:
            fired = True
            alerts.append(i)
        elif fired and value < threshold - HYSTERESIS:
            fired = False
    episode = np.cumsum(rained & ~np.append(False, rained[:-1]))
    right = [i for i in alerts if rained[i]]
    caught, episodes = len({int(episode[i]) for i in right}), int(episode[-1])
    precision = len(right) / len(alerts) if alerts else 0.0
    recall = caught / episodes if episodes else 0.0
    return {
        "alerts": len(alerts),
        "right": len(right),
        "episodes": episodes,
        "caught": caught,
        "f1": 2 * precision * recall / (precision + recall) if right else 0.0,
    }


def best_alert_threshold(p: np.ndarray, rained: np.ndarray) -> float:
    # Below the hysteresis the latch could never re-arm
    grid = np.round(np.arange(HYSTERESIS + 0.02, 0.99, 0.01), 2)
    return float(max(grid, key=lambda t: alert_scores(p, t, rained)["f1"]))


def f1_gain_interval(
    a: np.ndarray, b: np.ndarray, rained: np.ndarray, ts: np.ndarray, draws=2000
) -> list[float]:
    """95 % interval of f1(a) - f1(b), resampling whole weeks because rainy hours come in groups."""
    _, week = np.unique(ts // (7 * 24 * HOUR), return_inverse=True)

    def weekly(x):
        return np.bincount(week, weights=x.astype(float))

    wet, a_n, b_n = weekly(rained), weekly(a), weekly(b)
    a_hit, b_hit = weekly(a & rained), weekly(b & rained)
    pick = np.random.default_rng(0).integers(0, len(wet), (draws, len(wet)))

    def draw_f1(hit, n):
        total = n[pick].sum(axis=1) + wet[pick].sum(axis=1)
        return 2 * hit[pick].sum(axis=1) / np.maximum(total, 1)

    return [float(q) for q in np.quantile(draw_f1(a_hit, a_n) - draw_f1(b_hit, b_n), [0.025, 0.975])]


def evaluate(
    s: Series, train_start: date, val_start: date, test_start: date, end: date, altitude_m: float
) -> dict:
    rain, said = rain_ahead(s.actual["precipitation"]), rain_ahead(s.forecast["precipitation"])
    inputs = {"edge": edge_features(s), "server": features(s)}
    usable = np.isfinite(rain) & np.isfinite(said)
    for x in inputs.values():
        usable &= np.isfinite(x).all(axis=1)
    train = usable & period(s, train_start, val_start, WINDOW_H)
    val = usable & period(s, val_start, test_start, WINDOW_H)
    fit = usable & period(s, train_start, test_start, WINDOW_H)
    test = usable & period(s, test_start, end, WINDOW_H)
    for name, mask in (("train", train), ("validation", val), ("test", test)):
        if not mask.any() or not (rain[mask] == 1).any():
            raise ValueError(f"no usable rainy hours in the {name} period")
    rained = rain == 1

    p_sea = sea_level_pressure(s.actual["pressure"], altitude_m, s.actual["temperature"])
    answers = {
        "already_raining": (s.actual["precipitation"] >= WET_MM)[test],
        "zambretti": zambretti(p_sea, inputs["edge"][:, 0])[test],
    }
    fitted, pr_auc = {}, {}
    methods = {
        "edge": (inputs["edge"], fit_logistic),
        "edge_forest": (inputs["edge"], fit_forest),
        "server": (inputs["server"], fit_logistic),
        "server_forest": (inputs["server"], fit_forest),
    }
    for name, (x, learn) in methods.items():
        threshold = best_threshold(learn(x[train], rain[train]).probability(x[val]), rained[val])
        model = learn(x[fit], rain[fit])  # the threshold is settled: use all data before the test
        p = model.probability(x[test])
        fitted[name], pr_auc[name] = (model, threshold), average_precision(p, rained[test])
        answers[name] = p >= threshold
    answers["public_forecast"] = (said == 1)[test]
    x = inputs["edge"]
    alert_threshold = best_alert_threshold(
        fit_logistic(x[train], rain[train]).probability(x[val]), rained[val]
    )

    dry_now = (s.actual["precipitation"] < WET_MM)[test]
    models = {}
    for name, a in answers.items():
        models[name] = scores(a, rained[test])
        models[name]["dry_now"] = scores(a[dry_now], rained[test][dry_now])
        if name in pr_auc:
            models[name]["pr_auc"] = pr_auc[name]
            models[name]["f1_gain_vs_zambretti_95"] = f1_gain_interval(
                a, answers["zambretti"], rained[test], s.ts[test]
            )
    edge, threshold = fitted["edge"]
    return {
        "train_hours": int(fit.sum()),
        "test_hours": int(test.sum()),
        "test_rain_share": float(rained[test].mean()),
        "thresholds": {name: t for name, (_, t) in fitted.items()},
        "edge_model": {
            "features": list(EDGE_FEATURES),
            "mean": edge.mean.tolist(),
            "scale": edge.scale.tolist(),
            "coef": edge.coef.tolist(),
            "intercept": edge.intercept,
            "threshold": threshold,
            "alert_threshold": alert_threshold,
        },
        "alerts": {
            "zambretti": alert_scores(answers["zambretti"].astype(float), 0.5, rained[test]),
            "edge": alert_scores(edge.probability(x[test]), alert_threshold, rained[test]),
        },
        "models": models,
    }


def compare_inputs(s: Series, train_start: date, threshold_start: date, score_start: date, end: date) -> dict:
    """F1 of the edge model with inputs removed or added. Call it on years before the test year:
    choosing inputs by their test score would spoil the test."""
    x, rain = edge_features(s), rain_ahead(s.actual["precipitation"])
    pressure, temperature = s.actual["pressure"], s.actual["temperature"]
    sets = {
        "edge inputs": x,
        "without tendency": x[:, 1:],
        "without humidity": x[:, [0, 2, 3]],
        "with pressure level": np.column_stack([x, pressure]),
        "with temperature": np.column_stack([x, temperature]),
        "with pressure level and temperature": np.column_stack([x, pressure, temperature]),
    }
    usable = np.isfinite(rain) & np.isfinite(np.column_stack([x, pressure, temperature])).all(axis=1)
    train = usable & period(s, train_start, threshold_start, WINDOW_H)
    tune = usable & period(s, threshold_start, score_start, WINDOW_H)
    score = usable & period(s, score_start, end, WINDOW_H)
    result = {}
    for name, columns in sets.items():
        model = fit_logistic(columns[train], rain[train])
        threshold = best_threshold(model.probability(columns[tune]), rain[tune] == 1)
        result[name] = f1(model.probability(columns[score]) >= threshold, rain[score] == 1)
    return result


LABELS = {
    "already_raining": "Already raining",
    "zambretti": "Zambretti rule (baseline)",
    "edge": "Edge model (ESP32)",
    "edge_forest": "Random forest, edge inputs",
    "server": "Server model (Pi)",
    "server_forest": "Random forest, server inputs",
    "public_forecast": "Public forecast",
}


def markdown(report: dict) -> str:
    lines = [
        "| Method | Precision | Recall | F1 | False-alarm rate | PR-AUC | F1 when dry now |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, m in report["models"].items():
        auc = f"{m['pr_auc']:.2f}" if "pr_auc" in m else "–"
        lines.append(
            f"| {LABELS[name]} | {m['precision']:.0%} | {m['recall']:.0%} | {m['f1']:.2f} "
            f"| {m['false_alarm_rate']:.0%} | {auc} | {m['dry_now']['f1']:.2f} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Train and score the rain classifier")
    ap.add_argument("--data", default="data/openmeteo")
    ap.add_argument("--lat", type=float, default=os.environ.get("NIMBUS_LAT"))
    ap.add_argument("--lon", type=float, default=os.environ.get("NIMBUS_LON"))
    ap.add_argument("--altitude", type=float, default=44.0, help="metres; only the Zambretti rule uses it")
    ap.add_argument("--val-start", type=date.fromisoformat, default=date(2025, 1, 1))
    ap.add_argument("--test-start", type=date.fromisoformat, default=date(2026, 1, 1))
    ap.add_argument("--out", default="ml/results/rain.json")
    args = ap.parse_args(argv)
    if args.lat is None or args.lon is None:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    try:
        s = to_series(load_pairs(args.data, args.lat, args.lon))
        start = datetime.fromtimestamp(int(s.ts[0]), UTC).date()
        end = datetime.fromtimestamp(int(s.ts[-1]) + HOUR, UTC).date()
        result = evaluate(s, start, args.val_start, args.test_start, end, args.altitude)
        # One period earlier: thresholds on the year before validation, scores on validation
        tune_start = args.val_start - (args.test_start - args.val_start)
        result["edge_inputs_f1_on_validation"] = compare_inputs(
            s, start, tune_start, args.val_start, args.test_start
        )
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    report = {
        "question": f"at least {WET_MM} mm in one of the next {WINDOW_H} hours",
        "truth": "ERA5 reanalysis at the station's coordinates, not the station's rain plate",
        "latitude": args.lat,
        "longitude": args.lon,
        "altitude_m": args.altitude,
        "train_start": start.isoformat(),
        "validation_start": args.val_start.isoformat(),
        "test_start": args.test_start.isoformat(),
        "test_end_exclusive": end.isoformat(),
        **result,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(f"Test: {report['test_hours']} hours, rain follows in {report['test_rain_share']:.0%} of them\n")
    print(markdown(report))
    for name in report["thresholds"]:
        low, high = report["models"][name]["f1_gain_vs_zambretti_95"]
        print(f"{name}: F1 gain over Zambretti, 95 % interval {low:+.2f} to {high:+.2f}")
    print(f"\nAlerts the station would send (edge threshold {report['edge_model']['alert_threshold']}):")
    for name, a in report["alerts"].items():
        print(
            f"  {name}: {a['alerts']}, {a['right']} right, {a['caught']}/{a['episodes']} rain episodes caught"
        )
    print("\nEdge model F1 on the validation period, by inputs:")
    for name, value in report["edge_inputs_f1_on_validation"].items():
        print(f"  {name}: {value:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
