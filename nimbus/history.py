"""Years of hourly weather for the station's location, from Open-Meteo, as local CSV files.

    python -m nimbus.history --lat 33.5731 --lon -7.5898 --start 2022-01-01

Two sources, same variables, same hours:

- `archive`:  what the weather was (Historical Weather API, ERA5 reanalysis)
- `forecast`: what the public forecast said (Historical Forecast API: the first hours of
              every model run, stitched together, so a short-lead forecast)

One file per source and calendar year: `<out>/<lat>_<lon>/archive-2024.csv`. A year that is
already on disk is not downloaded again; only a year that doesn't cover the requested dates
is. Training code calls `load()` or `load_pairs()`, which never touch the network.

Temperature, humidity and pressure are values at `ts`. Precipitation is the total of the
hour *ending* at `ts`, so a model predicting from time t must only use rows with ts <= t.

Weather data by Open-Meteo.com (CC BY 4.0).
"""

from __future__ import annotations

import argparse
import csv
import logging
import os
import sys
import time
import urllib.error
import urllib.parse
from collections.abc import Callable
from dataclasses import astuple, dataclass, fields
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from nimbus.openmeteo import Fetch, http_get_json

log = logging.getLogger("nimbus.history")

SOURCES = {
    "archive": "https://archive-api.open-meteo.com/v1/archive",
    "forecast": "https://historical-forecast-api.open-meteo.com/v1/forecast",
}
# Left to choose, the archive answers with ECMWF IFS, which is also the model behind the archived
# forecasts until mid-November 2022: at our location both series were identical, so the forecast looked
# perfect. ERA5 is one model for all years, corrected with observations, and not a forecast source.
MODELS = {"archive": "era5_seamless"}
# Open-Meteo variable -> (Row field, unit we rely on)
VARIABLES = {
    "temperature_2m": ("temperature", "°C"),
    "relative_humidity_2m": ("humidity", "%"),
    "surface_pressure": ("pressure", "hPa"),
    "precipitation": ("precipitation", "mm"),
}
DEFAULT_START = date(2022, 1, 1)
# ERA5 reaches the archive about 5 days late. Files are never re-downloaded once they cover
# the dates, so stay clear of days that may still change.
SETTLE_DAYS = 7
HOUR = 3600
ATTEMPTS = 4


@dataclass(frozen=True)
class Row:
    ts: int  # unix time, UTC
    temperature: float | None
    humidity: float | None
    pressure: float | None  # surface pressure, like the station's BMP280
    precipitation: float | None


COLUMNS = tuple(f.name for f in fields(Row))


def midnight(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp())


def location_dir(out: str | Path, lat: float, lon: float) -> Path:
    return Path(out) / f"{lat:.4f}_{lon:.4f}"


def build_url(source: str, lat: float, lon: float, start: date, end: date) -> str:
    q = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "hourly": ",".join(VARIABLES),
        "timeformat": "unixtime",
        "timezone": "UTC",
    }
    if source in MODELS:
        q["models"] = MODELS[source]
    return f"{SOURCES[source]}?{urllib.parse.urlencode(q)}"


def parse(payload: dict, start: date, end: date) -> list[Row]:
    """Check the answer is what we asked for (every hour, expected units), then return its rows."""
    hourly, units = payload["hourly"], payload["hourly_units"]
    first = midnight(start)
    expected = list(range(first, midnight(end) + 24 * HOUR, HOUR))
    if hourly["time"] != expected:
        raise ValueError(
            f"expected {len(expected)} consecutive hours from {start}, got {len(hourly['time'])}"
        )
    for name, (_, unit) in VARIABLES.items():
        if units[name] != unit:
            raise ValueError(f"{name} is in {units[name]!r}, expected {unit!r}")
        if len(hourly[name]) != len(expected):
            raise ValueError(f"{name} has {len(hourly[name])} values for {len(expected)} hours")
        if all(v is None for v in hourly[name]):
            raise ValueError(f"{name} is empty from {start} to {end}")
    return [Row(*values) for values in zip(expected, *(hourly[n] for n in VARIABLES), strict=True)]


def write_csv(path: Path, rows: list[Row]) -> None:
    """Write next to the target, then rename: an interrupted run never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(COLUMNS)
        w.writerows(astuple(r) for r in rows)  # None is written as an empty cell
    os.replace(tmp, path)


def read_csv(path: Path) -> list[Row]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.reader(f)
        if tuple(next(reader, ())) != COLUMNS:
            raise ValueError(f"{path} doesn't have the columns {', '.join(COLUMNS)}: delete it and re-run")
        return [Row(int(ts), *(float(v) if v else None for v in values)) for ts, *values in reader]


def fetch_with_retry(url: str, fetch: Fetch, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Retry what can fix itself (network, 429, 5xx). A 400 means our request is wrong: raise."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return fetch(url)
        except OSError as e:  # URLError, HTTPError and timeouts are all OSErrors
            permanent = isinstance(e, urllib.error.HTTPError) and e.code != 429 and e.code < 500
            if permanent or attempt == ATTEMPTS:
                raise
            wait = 5 * 2 ** (attempt - 1)
            log.warning("attempt %d failed (%s), retrying in %d s", attempt, e, wait)
            sleep(wait)
    raise AssertionError("unreachable")


def download(
    out: str | Path,
    source: str,
    lat: float,
    lon: float,
    start: date,
    end: date,
    fetch: Fetch = http_get_json,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Make sure `source` is on disk from `start` to `end` (inclusive). Returns the API requests made."""
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    requests = 0
    for year in range(start.year, end.year + 1):
        a, b = max(start, date(year, 1, 1)), min(end, date(year, 12, 31))
        path = location_dir(out, lat, lon) / f"{source}-{year}.csv"
        if path.exists() and (have := read_csv(path)):
            have_a = datetime.fromtimestamp(have[0].ts, UTC).date()
            have_b = datetime.fromtimestamp(have[-1].ts, UTC).date()
            if have_a <= a and have_b >= b:
                log.info("%s %d: already on disk", source, year)
                continue
            a, b = min(a, have_a), max(b, have_b)  # extend the file, never shrink it
        rows = parse(fetch_with_retry(build_url(source, lat, lon, a, b), fetch, sleep), a, b)
        requests += 1
        write_csv(path, rows)
        log.info("%s %d: %d hours saved to %s", source, year, len(rows), path)
    return requests


def load(out: str | Path, source: str, lat: float, lon: float) -> list[Row]:
    """Every saved hour of one source, oldest first. Reads files only."""
    if source not in SOURCES:
        raise ValueError(f"unknown source {source!r}, expected one of {', '.join(SOURCES)}")
    paths = sorted(location_dir(out, lat, lon).glob(f"{source}-*.csv"))
    if not paths:
        raise FileNotFoundError(
            f"no {source} history for {lat}, {lon} in {out}: run python -m nimbus.history"
        )
    return [row for path in paths for row in read_csv(path)]


def load_pairs(out: str | Path, lat: float, lon: float) -> list[tuple[Row, Row]]:
    """(what happened, what the forecast said) for every hour present in both sources."""
    said = {r.ts: r for r in load(out, "forecast", lat, lon)}
    return [(r, said[r.ts]) for r in load(out, "archive", lat, lon) if r.ts in said]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Download Open-Meteo history for the station location")
    ap.add_argument("--out", default="data/openmeteo")
    ap.add_argument("--lat", type=float, default=os.environ.get("NIMBUS_LAT"))
    ap.add_argument("--lon", type=float, default=os.environ.get("NIMBUS_LON"))
    ap.add_argument("--start", type=date.fromisoformat, default=DEFAULT_START, help="YYYY-MM-DD")
    ap.add_argument("--end", type=date.fromisoformat, help=f"YYYY-MM-DD, default {SETTLE_DAYS} days ago")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    if args.lat is None or args.lon is None:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    latest = datetime.now(UTC).date() - timedelta(days=SETTLE_DAYS)
    end = args.end or latest
    if end > latest:
        ap.error(f"--end can't be after {latest}: more recent days may still change")
    if args.start > end:
        ap.error(f"--start {args.start} is after the end date {end}")

    requests = 0
    for source in SOURCES:
        try:
            requests += download(args.out, source, args.lat, args.lon, args.start, end)
        except (OSError, ValueError) as e:
            detail = e.read().decode(errors="replace") if isinstance(e, urllib.error.HTTPError) else ""
            print(f"{source} download failed: {e} {detail}".rstrip(), file=sys.stderr)
            return 1
    pairs = load_pairs(args.out, args.lat, args.lon)
    log.info("%d API requests, %d hours with both sources", requests, len(pairs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
