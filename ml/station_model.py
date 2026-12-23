"""Train the forecast the Pi serves: the Ridge baseline, on inputs the station really measures.

    python -m ml.station_model --lat 33.5731 --lon -7.5898

ml.baselines also uses rainfall in mm. The station only has a wet/dry plate, so this version
leaves it out. The coefficients and their 2026 scores go to nimbus/models/forecast.json, read
by nimbus/predict.py. The model that is served is the one that was scored: fitted on the years
before the test period, not on the test period too.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path

import numpy as np

from ml.baselines import LAGS, Series, evaluate, features, fit_ridge, markdown, period, shift, to_series
from nimbus.history import HOUR, load_pairs
from nimbus.predict import COLUMNS, MODEL_FILE

INPUTS = tuple(COLUMNS)


def train(s: Series, start: date, val_start: date, test_start: date, end: date, version: str) -> tuple:
    """(what nimbus/predict.py loads, the detailed scores)."""
    results = evaluate(s, start, val_start, test_start, end, INPUTS)
    x, models = features(s, INPUTS), []
    for r in results:
        now, h = s.actual[r["target"]], r["horizon_h"]
        change = shift(now, -h) - now
        fit = np.isfinite(x).all(axis=1) & np.isfinite(change) & period(s, start, test_start, h)
        ridge = fit_ridge(x[fit], change[fit], r["alpha"])
        models.append(
            {
                "target": r["target"],
                "horizon_h": h,
                "test_mae": {name: round(m["mae"], 3) for name, m in r["models"].items()},
                "mean": ridge.mean.tolist(),
                "scale": ridge.scale.tolist(),
                "weights": ridge.weights.tolist(),
                "intercept": ridge.intercept,
            }
        )
    model = {
        "version": version,
        "truth": "ERA5 reanalysis, not station readings",
        "train_start": start.isoformat(),
        "test_start": test_start.isoformat(),
        "test_end_exclusive": end.isoformat(),
        "inputs": list(INPUTS),
        "lags": list(LAGS),
        "models": models,
    }
    return model, results


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Train the forecast model served by the API")
    ap.add_argument("--data", default="data/openmeteo")
    ap.add_argument("--lat", type=float, default=os.environ.get("NIMBUS_LAT"))
    ap.add_argument("--lon", type=float, default=os.environ.get("NIMBUS_LON"))
    ap.add_argument("--val-start", type=date.fromisoformat, default=date(2025, 1, 1))
    ap.add_argument("--test-start", type=date.fromisoformat, default=date(2026, 1, 1))
    ap.add_argument("--version", default="1.0.0")
    ap.add_argument("--out", default=str(MODEL_FILE))
    args = ap.parse_args(argv)
    if args.lat is None or args.lon is None:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    try:
        s = to_series(load_pairs(args.data, args.lat, args.lon))
        start = datetime.fromtimestamp(int(s.ts[0]), UTC).date()
        end = datetime.fromtimestamp(int(s.ts[-1]) + HOUR, UTC).date()
        model, results = train(s, start, args.val_start, args.test_start, end, args.version)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(model, indent=1) + "\n", encoding="utf-8", newline="\n")
    sys.stdout.reconfigure(encoding="utf-8")
    print(markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
