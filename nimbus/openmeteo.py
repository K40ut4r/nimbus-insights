"""Public forecast for the station's location, from Open-Meteo (free, no API key).

The API is called at most once every 15 minutes, whatever asks for it: Open-Meteo
updates its models hourly at best, so faster polling only wastes their free service.
Every fetch is stored in the `forecasts` table, which is what the "do we beat the
public forecast?" comparison is scored against later.

We ask for `surface_pressure` (pressure at ground level), which is comparable with the
station's BMP280. `pressure_msl` is reduced to sea level and is not.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import time
import urllib.parse
import urllib.request
from collections.abc import Callable

from nimbus import db

log = logging.getLogger("nimbus.openmeteo")

URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = (
    "temperature_2m",
    "relative_humidity_2m",
    "surface_pressure",
    "precipitation",
    "precipitation_probability",
)
MIN_INTERVAL_S = 15 * 60

Fetch = Callable[[str], dict]


def build_url(lat: float, lon: float, days: int = 2) -> str:
    q = {
        "latitude": f"{lat:.4f}",
        "longitude": f"{lon:.4f}",
        "hourly": ",".join(HOURLY),
        "timeformat": "unixtime",
        "timezone": "UTC",
        "forecast_days": str(days),
    }
    return f"{URL}?{urllib.parse.urlencode(q)}"


def http_get_json(url: str) -> dict:
    req = urllib.request.Request(
        url, headers={"User-Agent": "nimbus-insights (school weather station project)"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def parse(payload: dict) -> list[tuple]:
    """Open-Meteo hourly arrays -> rows (valid_ts, temperature, humidity, pressure, precip, precip_prob)."""
    hourly = payload["hourly"]
    times = hourly["time"]
    cols = [hourly.get(name, [None] * len(times)) for name in HOURLY]
    if any(len(c) != len(times) for c in cols):
        raise ValueError("Open-Meteo hourly arrays have different lengths")
    return [(int(t), *(c[i] for c in cols)) for i, t in enumerate(times)]


class ForecastCache:
    def __init__(self, conn: sqlite3.Connection, lat: float, lon: float, fetch: Fetch = http_get_json):
        self.conn, self.lat, self.lon, self.fetch = conn, lat, lon, fetch

    def last_fetch(self) -> int | None:
        return self.conn.execute("SELECT MAX(fetched_at) FROM forecasts").fetchone()[0]

    def refresh(self, now: int | None = None) -> bool:
        """Fetch a new forecast unless the last one is under 15 min old. True if fetched."""
        now = int(time.time()) if now is None else now
        last = self.last_fetch()
        if last is not None and now - last < MIN_INTERVAL_S:
            return False
        rows = parse(self.fetch(build_url(self.lat, self.lon)))
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO forecasts VALUES (?, ?, ?, ?, ?, ?, ?)", [(now, *r) for r in rows]
            )
        log.info("stored %d forecast hours", len(rows))
        return True


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Fetch the Open-Meteo forecast every 15 min into the Nimbus DB")
    ap.add_argument("--db", default=os.environ.get("NIMBUS_DB", "data/nimbus.db"))
    ap.add_argument("--lat", type=float, default=float(os.environ.get("NIMBUS_LAT", "0")))
    ap.add_argument("--lon", type=float, default=float(os.environ.get("NIMBUS_LON", "0")))
    ap.add_argument("--once", action="store_true", help="fetch once (if due) and exit")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.lat == 0 and args.lon == 0:
        ap.error("set the station location with --lat/--lon or NIMBUS_LAT/NIMBUS_LON")
    os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    cache = ForecastCache(db.connect(args.db), args.lat, args.lon)
    while True:
        try:
            cache.refresh()
        except Exception as e:  # network down, API error: log and retry next cycle
            log.warning("forecast fetch failed: %s", e)
        if args.once:
            return 0
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main())
