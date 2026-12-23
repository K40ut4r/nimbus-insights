"""Temperature and pressure 1, 2 and 3 hours ahead: the scores every later model has to beat.

    python -m nimbus.history --lat 33.5731 --lon -7.5898    # once, to get the data
    python -m ml.baselines   --lat 33.5731 --lon -7.5898

Four ways to predict the value at t+h, standing at time t:

- persistence:       it stays what it is now
- public forecast:   what Open-Meteo said for t+h
- forecast anchored: the value now + the change Open-Meteo announced between t and t+h
- ridge:             a linear model on the last 24 hours and the time of day and year

Rules that keep the scores honest:

- The split follows time: train, then validation (picks Ridge's alpha), then test. Nothing is
  shuffled, and a row belongs to a period only if its inputs *and* its target are inside it.
- Ridge only sees rows with ts <= t.
- The archived forecast stitches the first hours of successive runs, so its value for t+h can
  come from a run made after t. It is therefore never an input to Ridge. As an opponent it is,
  if anything, stronger than the forecast people really had at time t.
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

from nimbus.history import HOUR, Row, load_pairs, midnight

TARGETS = {"temperature": "°C", "pressure": "hPa"}
HORIZONS = (1, 2, 3)
LAGS = (1, 2, 3, 6, 12, 23, 24)
MAX_LAG = max(LAGS)
ALPHAS = (0.1, 1.0, 10.0, 100.0, 1000.0)
INPUTS = ("temperature", "humidity", "pressure", "precipitation")


@dataclass(frozen=True)
class Series:
    """Hourly columns on a gap-free time axis; missing values are NaN."""

    ts: np.ndarray
    actual: dict[str, np.ndarray]
    forecast: dict[str, np.ndarray]


def to_series(pairs: list[tuple[Row, Row]]) -> Series:
    """Put the rows on a regular hourly axis, so "3 rows later" always means "3 hours later"."""
    if not pairs:
        raise ValueError("no hours with both sources")
    first, last = pairs[0][0].ts, pairs[-1][0].ts
    ts = np.arange(first, last + HOUR, HOUR)
    at = np.array([(was.ts - first) // HOUR for was, _ in pairs])

    def column(rows: list[Row], name: str) -> np.ndarray:
        out = np.full(len(ts), np.nan)
        out[at] = [np.nan if (v := getattr(r, name)) is None else v for r in rows]
        return out

    was, said = [p[0] for p in pairs], [p[1] for p in pairs]
    return Series(ts, {n: column(was, n) for n in INPUTS}, {n: column(said, n) for n in INPUTS})


def shift(x: np.ndarray, hours: int) -> np.ndarray:
    """shift(x, 3)[t] is x three hours before t; shift(x, -3)[t] three hours after. NaN off the ends."""
    out = np.full(len(x), np.nan)
    if hours > 0:
        out[hours:] = x[:-hours]
    elif hours < 0:
        out[:hours] = x[-hours:]
    else:
        out[:] = x
    return out


def features(s: Series, inputs: tuple[str, ...] = INPUTS) -> np.ndarray:
    """One row per hour t, built only from measurements at or before t."""
    cols = [s.actual[n] for n in inputs]
    for name in ("temperature", "humidity", "pressure"):
        now = s.actual[name]
        cols += [now - shift(now, lag) for lag in LAGS]
    day = 2 * np.pi * (s.ts % 86400) / 86400
    year = 2 * np.pi * s.ts / (365.25 * 86400)
    daily = [np.sin(day), np.cos(day), np.sin(2 * day), np.cos(2 * day)]
    yearly = [np.sin(year), np.cos(year)]
    # The products let the daily cycle change with the season
    cols += daily + yearly + [d * y for d in daily for y in yearly]
    return np.column_stack(cols)


def period(s: Series, start: date, end: date, horizon: int) -> np.ndarray:
    """Hours t whose inputs (from t-24 h) and target (t+horizon) all fall in [start, end)."""
    return (s.ts - MAX_LAG * HOUR >= midnight(start)) & (s.ts + horizon * HOUR < midnight(end))


def scores(error: np.ndarray) -> dict[str, float]:
    return {"mae": float(np.mean(np.abs(error))), "rmse": float(np.sqrt(np.mean(error**2)))}


@dataclass(frozen=True)
class RidgeModel:
    mean: np.ndarray
    scale: np.ndarray
    weights: np.ndarray
    intercept: float

    def predict(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) / self.scale @ self.weights + self.intercept


def fit_ridge(x: np.ndarray, y: np.ndarray, alpha: float) -> RidgeModel:
    """Least squares + alpha * |weights|^2 on standardised inputs, solved exactly."""
    mean, scale = x.mean(axis=0), x.std(axis=0)
    scale = np.where(scale > 0, scale, 1.0)  # a constant column carries no information
    z, intercept = (x - mean) / scale, float(y.mean())
    weights = np.linalg.solve(z.T @ z + alpha * np.eye(z.shape[1]), z.T @ (y - intercept))
    return RidgeModel(mean, scale, weights, intercept)


def month_of(ts: np.ndarray) -> np.ndarray:
    return ts.astype("datetime64[s]").astype("datetime64[M]")


def evaluate(
    s: Series,
    train_start: date,
    val_start: date,
    test_start: date,
    end: date,
    inputs: tuple[str, ...] = INPUTS,
) -> list[dict]:
    """Score every method on exactly the same test hours."""
    x = features(s, inputs)
    results = []
    for target, unit in TARGETS.items():
        now, said = s.actual[target], s.forecast[target]
        for h in HORIZONS:
            truth, said_then = shift(now, -h), shift(said, -h)
            change = truth - now  # Ridge predicts the change: predicting 0 is persistence
            usable = (
                np.isfinite(x).all(axis=1) & np.isfinite(change) & np.isfinite(said) & np.isfinite(said_then)
            )
            train = usable & period(s, train_start, val_start, h)
            val = usable & period(s, val_start, test_start, h)
            fit = usable & period(s, train_start, test_start, h)
            test = usable & period(s, test_start, end, h)
            for name, mask in (("train", train), ("validation", val), ("test", test)):
                if not mask.any():
                    raise ValueError(f"no usable hours in the {name} period")

            def val_rmse(alpha, train=train, val=val, change=change):
                return scores(fit_ridge(x[train], change[train], alpha).predict(x[val]) - change[val])["rmse"]

            alpha = min(ALPHAS, key=val_rmse)
            ridge = fit_ridge(x[fit], change[fit], alpha)  # alpha is settled: use all data before the test
            predictions = {
                "persistence": now[test],
                "public_forecast": said_then[test],
                "forecast_anchored": (now + said_then - said)[test],
                "ridge": now[test] + ridge.predict(x[test]),
            }
            errors = {name: p - truth[test] for name, p in predictions.items()}
            models = {name: scores(e) for name, e in errors.items()}
            base = models["persistence"]["rmse"]
            months = month_of(s.ts[test])
            for name, m in models.items():
                m["skill"] = 1 - m["rmse"] / base  # > 0 beats persistence
                m["months_won"] = sum(
                    scores(errors[name][months == k])["rmse"]
                    < scores(errors["persistence"][months == k])["rmse"]
                    for k in np.unique(months)
                )
            results.append(
                {
                    "target": target,
                    "unit": unit,
                    "horizon_h": h,
                    "alpha": alpha,
                    "train_hours": int(fit.sum()),
                    "test_hours": int(test.sum()),
                    "test_months": len(np.unique(months)),
                    "models": models,
                }
            )
    return results


def markdown(results: list[dict]) -> str:
    lines = [
        "| Predicting | Persistence | Public forecast | Forecast, anchored | Ridge | Ridge vs persistence |",
        "|---|---|---|---|---|---|",
    ]
    for r in results:
        m = r["models"]
        cells = [f"{m[k]['mae']:.2f} / {m[k]['rmse']:.2f}" for k in m]
        lines.append(
            f"| {r['target']} +{r['horizon_h']} h ({r['unit']}) | {' | '.join(cells)} "
            f"| {m['ridge']['skill']:+.0%}, better in {m['ridge']['months_won']}/{r['test_months']} months |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Score the baselines for the 1-3 h forecast")
    ap.add_argument("--data", default="data/openmeteo")
    ap.add_argument("--lat", type=float, default=os.environ.get("NIMBUS_LAT"))
    ap.add_argument("--lon", type=float, default=os.environ.get("NIMBUS_LON"))
    ap.add_argument("--val-start", type=date.fromisoformat, default=date(2025, 1, 1))
    ap.add_argument("--test-start", type=date.fromisoformat, default=date(2026, 1, 1))
    ap.add_argument("--out", default="ml/results/baselines.json")
    args = ap.parse_args(argv)
    if args.lat is None or args.lon is None:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    try:
        s = to_series(load_pairs(args.data, args.lat, args.lon))
        start = datetime.fromtimestamp(int(s.ts[0]), UTC).date()
        end = datetime.fromtimestamp(int(s.ts[-1]) + HOUR, UTC).date()
        results = evaluate(s, start, args.val_start, args.test_start, end)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    report = {
        "truth": "ERA5 reanalysis at the station's coordinates, not station readings",
        "latitude": args.lat,
        "longitude": args.lon,
        "train_start": start.isoformat(),
        "validation_start": args.val_start.isoformat(),
        "test_start": args.test_start.isoformat(),
        "test_end_exclusive": end.isoformat(),
        "results": results,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print("MAE / RMSE on the test period\n")
    print(markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
