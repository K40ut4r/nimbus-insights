"""Read-only HTTP API over the Nimbus database (FastAPI).

    GET /stations                 every station, last reading time, online/offline
    GET /now?station=node1        latest reading + public forecast for this hour
    GET /history?station=&hours=  readings for charts, averaged into <= 600 points
    GET /forecast?hours=          latest Open-Meteo forecast from now on
    GET /predict?station=         our temperature and pressure for +1, +2, +3 h, next to Open-Meteo's
    GET /                         the dashboard, if its folder is there
    GET /health                   DB reachable, data freshness, rejected messages

Safe to expose through a tunnel:
- the database is opened read-only (`mode=ro`): no request can change data;
- every query is parameterised, and `hours` is bounded;
- a per-client token bucket answers 429 beyond the configured rate.

Run: uvicorn nimbus.api:app  (reads NIMBUS_DB, NIMBUS_RATE_PER_MIN, NIMBUS_CORS_ORIGINS,
NIMBUS_DASHBOARD)
"""

from __future__ import annotations

import mimetypes
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from nimbus import __version__, db
from nimbus.predict import predict

MAX_POINTS = 600
STALE_AFTER_S = 15 * 60


class RateLimiter:
    """Token bucket per client key: `rate_per_min` sustained, bursts up to `burst`."""

    def __init__(self, rate_per_min: float, burst: int, clock=time.monotonic):
        self.rate = rate_per_min / 60.0
        self.burst = burst
        self.clock = clock
        self.buckets: dict[str, tuple[float, float]] = {}
        self.lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, float]:
        """(allowed, seconds until the next token)."""
        now = self.clock()
        with self.lock:
            tokens, last = self.buckets.get(key, (float(self.burst), now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1:
                self.buckets[key] = (tokens - 1, now)
                return True, 0.0
            self.buckets[key] = (tokens, now)
            if len(self.buckets) > 10_000:  # forget idle clients so memory stays bounded
                self.buckets = {k: v for k, v in self.buckets.items() if now - v[1] < 600}
            return False, (1 - tokens) / self.rate


def create_app(
    db_path: str | Path,
    *,
    rate_per_min: float = 120,
    burst: int = 30,
    cors_origins: tuple[str, ...] = ("*",),
    trust_proxy: bool = False,
    dashboard: str | Path | None = None,
    clock=time.time,
) -> FastAPI:
    app = FastAPI(title="Nimbus Insights API", version=__version__, docs_url="/docs", redoc_url=None)
    app.add_middleware(
        CORSMiddleware, allow_origins=list(cors_origins), allow_methods=["GET"], allow_headers=[]
    )
    limiter = RateLimiter(rate_per_min, burst)

    @app.middleware("http")
    async def rate_limit(request: Request, call_next):
        # Behind Cloudflare Tunnel every request comes from the tunnel: use the header it sets.
        key = (request.headers.get("cf-connecting-ip") if trust_proxy else None) or (
            request.client.host if request.client else "unknown"
        )
        ok, retry = limiter.allow(key)
        if not ok:
            return JSONResponse(
                {"detail": "rate limit exceeded"},
                status_code=429,
                headers={"Retry-After": str(int(retry) + 1)},
            )
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "public, max-age=15")
        return response

    @contextmanager
    def conn() -> Iterator[sqlite3.Connection]:
        try:
            c = db.connect_readonly(db_path)
        except sqlite3.OperationalError as e:
            raise HTTPException(503, "database unavailable") from e
        try:
            yield c
        finally:
            c.close()

    def pick_station(c: sqlite3.Connection, station: str | None) -> str:
        if station:
            if not c.execute("SELECT 1 FROM readings WHERE station = ? LIMIT 1", (station,)).fetchone():
                raise HTTPException(404, f"no data for station {station!r}")
            return station
        row = c.execute("SELECT station FROM readings ORDER BY ts DESC LIMIT 1").fetchone()
        if not row:
            raise HTTPException(404, "no readings yet")
        return row[0]

    @app.get("/stations")
    def stations():
        with conn() as c:
            rows = c.execute(
                "SELECT r.station, MAX(r.ts) AS last_ts, COUNT(*) AS readings, s.status, s.changed_at "
                "FROM readings r LEFT JOIN station_status s USING (station) "
                "GROUP BY r.station ORDER BY r.station"
            ).fetchall()
        return [dict(r) for r in rows]

    @app.get("/now")
    def now(station: str | None = Query(None, pattern=r"^[a-z0-9-]{3,32}$")):
        t = int(clock())
        with conn() as c:
            st = pick_station(c, station)
            r = c.execute(
                "SELECT * FROM readings WHERE station = ? ORDER BY ts DESC, seq DESC LIMIT 1", (st,)
            ).fetchone()
            status = c.execute(
                "SELECT status, changed_at FROM station_status WHERE station = ?", (st,)
            ).fetchone()
            fc = c.execute(
                "SELECT valid_ts, temperature, humidity, surface_pressure, precipitation, precip_probability "
                "FROM forecasts WHERE fetched_at = (SELECT MAX(fetched_at) FROM forecasts) "
                "AND valid_ts <= ? ORDER BY valid_ts DESC LIMIT 1",
                (t,),
            ).fetchone()
        reading = dict(r)
        reading["rain_wet"] = bool(reading["rain_wet"])
        reading.pop("received_at")
        return {
            "station": st,
            "reading": reading,
            "age_s": t - reading["ts"],
            "stale": t - reading["ts"] > STALE_AFTER_S,
            "status": dict(status) if status else None,
            "public_forecast": dict(fc) if fc else None,
        }

    @app.get("/history")
    def history(
        station: str | None = Query(None, pattern=r"^[a-z0-9-]{3,32}$"),
        hours: int = Query(24, ge=1, le=24 * 31),
    ):
        t = int(clock())
        since = t - hours * 3600
        bucket = max(60, (hours * 3600) // MAX_POINTS)
        with conn() as c:
            st = pick_station(c, station)
            rows = c.execute(
                "SELECT (ts / :b) * :b AS ts, ROUND(AVG(t), 2) AS t, ROUND(AVG(h), 1) AS h, "
                "ROUND(AVG(p), 2) AS p, "
                "ROUND(AVG(light), 3) AS light, ROUND(AVG(rain_a), 3) AS rain_a, MAX(rain_wet) AS rain_wet, "
                "COUNT(*) AS n FROM readings WHERE station = :s AND readings.ts >= :since "
                "GROUP BY readings.ts / :b ORDER BY 1",
                {"b": bucket, "s": st, "since": since},
            ).fetchall()
        return {
            "station": st,
            "hours": hours,
            "bucket_s": bucket,
            "points": [dict(r) | {"rain_wet": bool(r["rain_wet"])} for r in rows],
        }

    @app.get("/alerts")
    def alerts(
        station: str | None = Query(None, pattern=r"^[a-z0-9-]{3,32}$"),
        hours: int = Query(24, ge=1, le=24 * 31),
        limit: int = Query(5, ge=1, le=100),
    ):
        since = int(clock()) - hours * 3600
        with conn() as c:
            st = pick_station(c, station)
            rows = c.execute(
                "SELECT ts, type, p, source, detail FROM alerts WHERE station = ? AND ts >= ? "
                "ORDER BY ts DESC, id DESC LIMIT ?",
                (st, since, limit),
            ).fetchall()
        return {"station": st, "hours": hours, "alerts": [dict(r) for r in rows]}  # newest first

    @app.get("/forecast")
    def forecast(hours: int = Query(24, ge=1, le=48)):
        t = int(clock())
        with conn() as c:
            fetched = c.execute("SELECT MAX(fetched_at) FROM forecasts").fetchone()[0]
            if fetched is None:
                raise HTTPException(404, "no forecast fetched yet")
            rows = c.execute(
                "SELECT valid_ts, temperature, humidity, surface_pressure, precipitation, precip_probability "
                "FROM forecasts WHERE fetched_at = ? AND valid_ts >= ? AND valid_ts < ? ORDER BY valid_ts",
                (fetched, t - 3600, t + hours * 3600),
            ).fetchall()
        return {"fetched_at": fetched, "source": "open-meteo", "hours": [dict(r) for r in rows]}

    def public_at(c: sqlite3.Connection, ts: int) -> dict | None:
        """The latest public forecast at `ts`, on a straight line between its two nearest hours."""
        q = (
            "SELECT valid_ts, temperature, surface_pressure FROM forecasts "
            "WHERE fetched_at = (SELECT MAX(fetched_at) FROM forecasts) AND "
        )
        before = c.execute(q + "valid_ts <= ? ORDER BY valid_ts DESC LIMIT 1", (ts,)).fetchone()
        after = c.execute(q + "valid_ts >= ? ORDER BY valid_ts LIMIT 1", (ts,)).fetchone()
        if not before or not after or None in tuple(before) or None in tuple(after):
            return None
        span = after["valid_ts"] - before["valid_ts"]
        part = (ts - before["valid_ts"]) / span if span else 0.0

        def between(column):
            return round(before[column] + part * (after[column] - before[column]), 2)

        return {"temperature": between("temperature"), "pressure": between("surface_pressure")}

    @app.get("/predict")
    def predict_next_hours(station: str | None = Query(None, pattern=r"^[a-z0-9-]{3,32}$")):
        with conn() as c:
            st = pick_station(c, station)
            ours = predict(c, st)
            if ours is None:  # the model needs the last 24 h of readings
                return {"station": st, "ready": False, "hours": []}
            hours = [h | {"public": public_at(c, h["valid_ts"])} for h in ours.pop("hours")]
        return {"station": st, "ready": True, **ours, "hours": hours}

    @app.get("/health")
    def health():
        t = int(clock())
        try:
            with conn() as c:
                last = c.execute("SELECT station, MAX(ts) AS ts FROM readings GROUP BY station").fetchall()
                rejected = c.execute(
                    "SELECT COUNT(*) FROM quality_events WHERE kind = 'rejected' AND at >= ?", (t - 86400,)
                ).fetchone()[0]
                fetched = c.execute("SELECT MAX(fetched_at) FROM forecasts").fetchone()[0]
        except HTTPException:
            return JSONResponse({"ok": False, "db": "unavailable"}, status_code=503)
        stations = {r["station"]: {"last_ts": r["ts"], "age_s": t - r["ts"]} for r in last}
        fresh = bool(stations) and all(s["age_s"] <= STALE_AFTER_S for s in stations.values())
        return {
            "ok": fresh,
            "version": __version__,
            "db": "ok",
            "stations": stations,
            "rejected_24h": rejected,
            "forecast_age_s": None if fetched is None else t - fetched,
        }

    if dashboard and Path(dashboard).is_dir():
        mount_page(app, "/", dashboard)  # last: routes win
    return app


def mount_page(app: FastAPI, at: str, folder: str | Path) -> None:
    # Windows can map .js to text/plain in its registry, and browsers then refuse the module
    mimetypes.add_type("text/javascript", ".js")
    app.mount(at, StaticFiles(directory=folder, html=True))


def _from_env() -> FastAPI:
    origins = tuple(o.strip() for o in os.environ.get("NIMBUS_CORS_ORIGINS", "*").split(",") if o.strip())
    return create_app(
        os.environ.get("NIMBUS_DB", "data/nimbus.db"),
        rate_per_min=float(os.environ.get("NIMBUS_RATE_PER_MIN", "120")),
        cors_origins=origins,
        trust_proxy=os.environ.get("NIMBUS_TRUST_PROXY", "0") == "1",
        dashboard=os.environ.get("NIMBUS_DASHBOARD", "dashboard"),
    )


def __getattr__(name: str):  # `uvicorn nimbus.api:app` builds the app from the environment, lazily
    if name == "app":
        return _from_env()
    raise AttributeError(name)
