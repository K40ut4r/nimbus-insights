"""Record one real week for the public demo: dashboard/replay.json.

    python -m nimbus.replay --lat 33.5731 --lon -7.5898 --place Casablanca

It holds the hourly weather (ERA5), what the public forecast said, and what our model answers when
it is given only the hours before. The week is always the last one in the downloaded history: it
isn't picked for its scores. Needs `python -m nimbus.history` first.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from nimbus.history import HOUR, Row, load_pairs
from nimbus.predict import COLUMNS, LAGS, forecast_from, load_model

DAY = 24
PLAYED_H = 7 * DAY
BEFORE_H = 7 * DAY  # so that the 7-day charts are full from the first moment
AHEAD_H = 3


def record(pairs: list[tuple[Row, Row]], place: str) -> dict:
    """The last week of `pairs`, plus the week before it for the charts."""
    pairs = pairs[-(BEFORE_H + PLAYED_H + AHEAD_H) :]
    if len(pairs) < BEFORE_H + PLAYED_H + AHEAD_H:
        raise ValueError("not enough history: two weeks are needed")
    first = pairs[0][0].ts
    if any(was.ts != first + i * HOUR for i, (was, _) in enumerate(pairs)):
        raise ValueError("the last two weeks have missing hours")
    wanted = [getattr(row, name) for pair in pairs for row in pair for name in COLUMNS]
    if None in wanted or any(was.precipitation is None for was, _ in pairs):
        raise ValueError("the last two weeks have missing values")

    predictions = []
    for i in range(BEFORE_H, BEFORE_H + PLAYED_H):
        values = {name: {lag: getattr(pairs[i - lag][0], name) for lag in (0, *LAGS)} for name in COLUMNS}
        predictions.append(forecast_from(pairs[i][0].ts, values))
    return {
        "source": "ERA5 and archived forecasts by Open-Meteo.com (CC BY 4.0)",
        "place": place,
        "model_version": load_model()["version"],
        "hours": [
            {
                "ts": was.ts,
                "t": was.temperature,
                "h": was.humidity,
                "p": was.pressure,
                "rain_mm": was.precipitation,
                "public": {"temperature": said.temperature, "pressure": said.pressure},
            }
            for was, said in pairs
        ],
        "predictions": predictions,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Record the last week of history for the public demo")
    ap.add_argument("--data", default="data/openmeteo")
    ap.add_argument("--lat", type=float, default=os.environ.get("NIMBUS_LAT"))
    ap.add_argument("--lon", type=float, default=os.environ.get("NIMBUS_LON"))
    ap.add_argument("--place", required=True, help="name shown on the page")
    ap.add_argument("--out", default="dashboard/replay.json")
    args = ap.parse_args(argv)
    if args.lat is None or args.lon is None:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    try:
        recording = record(load_pairs(args.data, args.lat, args.lon), args.place)
    except (FileNotFoundError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    text = json.dumps(recording, separators=(",", ":"), ensure_ascii=False) + "\n"
    Path(args.out).write_text(text, encoding="utf-8", newline="\n")
    print(f"{args.out}: {len(recording['predictions'])} hours to replay")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
