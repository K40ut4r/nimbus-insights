"""Our forecast for the next 3 hours, from the station's own readings.

The Ridge models are trained by `python -m ml.station_model`, which writes
`nimbus/models/forecast.json`. Predicting is a weighted sum, so the Pi needs no ML library.
The inputs must be built exactly as in training: tests/test_predict.py compares the two.
"""

from __future__ import annotations

import json
import math
import sqlite3
from functools import cache
from pathlib import Path

HOUR = 3600
LAGS = (1, 2, 3, 6, 12, 23, 24)
COLUMNS = {"temperature": "t", "humidity": "h", "pressure": "p"}  # model name -> readings column
HALF_WINDOW_S = 10 * 60  # a past value is the mean of the readings within 10 min of it
MODEL_FILE = Path(__file__).parent / "models" / "forecast.json"


@cache
def load_model(path: Path = MODEL_FILE) -> dict:
    model = json.loads(path.read_text(encoding="utf-8"))
    if tuple(model["lags"]) != LAGS or tuple(model["inputs"]) != tuple(COLUMNS):
        raise ValueError(f"{path} was trained on other inputs: run python -m ml.station_model")
    return model


def features(ts: float, values: dict[str, dict[int, float]]) -> list[float]:
    """values[name][lag] is the measurement `lag` hours before ts. Order as in ml.baselines.features."""
    now = [values[name][0] for name in COLUMNS]
    changes = [values[name][0] - values[name][lag] for name in COLUMNS for lag in LAGS]
    day = 2 * math.pi * (ts % 86400) / 86400
    year = 2 * math.pi * ts / (365.25 * 86400)
    daily = [math.sin(day), math.cos(day), math.sin(2 * day), math.cos(2 * day)]
    yearly = [math.sin(year), math.cos(year)]
    return now + changes + daily + yearly + [d * y for d in daily for y in yearly]


def past_values(conn: sqlite3.Connection, station: str, ts: int) -> dict[str, dict[int, float]] | None:
    """The measurements the model needs, or None if part of the last 24 h is missing."""
    values: dict[str, dict[int, float]] = {name: {} for name in COLUMNS}
    for lag in (0, *LAGS):
        at = ts - lag * HOUR
        row = conn.execute(
            "SELECT AVG(t) AS t, AVG(h) AS h, AVG(p) AS p FROM readings "
            "WHERE station = ? AND ts BETWEEN ? AND ?",
            (station, at - HALF_WINDOW_S, at + (HALF_WINDOW_S if lag else 0)),
        ).fetchone()
        if row["t"] is None:
            return None
        for name, column in COLUMNS.items():
            values[name][lag] = row[column]
    return values


def predict(conn: sqlite3.Connection, station: str) -> dict | None:
    """Temperature and pressure 1, 2 and 3 h after the newest reading, or None without enough history."""
    ts = conn.execute("SELECT MAX(ts) FROM readings WHERE station = ?", (station,)).fetchone()[0]
    values = past_values(conn, station, ts) if ts is not None else None
    return None if values is None else forecast_from(ts, values)


def forecast_from(ts: int, values: dict[str, dict[int, float]]) -> dict:
    """The forecast made at `ts` from the measurements of the last 24 h (see `features`)."""
    model = load_model()
    x = features(ts, values)
    hours: dict[int, dict] = {}
    for m in model["models"]:
        terms = zip(x, m["mean"], m["scale"], m["weights"], strict=True)
        change = m["intercept"] + sum((v - mean) / scale * w for v, mean, scale, w in terms)
        h = m["horizon_h"]
        hour = hours.setdefault(h, {"horizon_h": h, "valid_ts": ts + h * HOUR})
        hour[m["target"]] = round(values[m["target"]][0] + change, 2)
    return {"made_at": ts, "model_version": model["version"], "hours": [hours[h] for h in sorted(hours)]}
