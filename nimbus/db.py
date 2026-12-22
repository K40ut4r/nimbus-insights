"""SQLite storage for the gateway.

One file, WAL mode: the ingest process is the only writer, the API opens it read-only.
That is plenty for one station at one reading per minute (~525k rows a year).
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS readings (
    station     TEXT    NOT NULL,
    ts          INTEGER NOT NULL,          -- unix seconds, from the station (NTP)
    seq         INTEGER NOT NULL,
    t           REAL    NOT NULL,
    h           REAL    NOT NULL,
    p           REAL    NOT NULL,          -- hPa, STATION pressure
    t_bmp       REAL,
    light       REAL    NOT NULL,
    rain_a      REAL    NOT NULL,
    rain_wet    INTEGER NOT NULL,
    vbat        REAL,
    rssi        INTEGER NOT NULL,
    fw          TEXT    NOT NULL,
    mode        TEXT    NOT NULL,
    received_at INTEGER NOT NULL,          -- unix seconds, server clock
    PRIMARY KEY (station, ts, seq)         -- QoS 1 may deliver twice: the second copy is ignored
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS alerts (
    id          INTEGER PRIMARY KEY,
    station     TEXT    NOT NULL,
    ts          INTEGER NOT NULL,
    type        TEXT    NOT NULL,
    p           REAL,
    source      TEXT    NOT NULL,
    detail      TEXT,
    received_at INTEGER NOT NULL,
    UNIQUE (station, ts, type, source)
);

CREATE TABLE IF NOT EXISTS station_status (
    station     TEXT PRIMARY KEY,
    status      TEXT    NOT NULL,          -- online / offline (offline = broker Last Will)
    changed_at  INTEGER NOT NULL
);

-- Data-quality events: never silent. seq_gap, seq_reset, duplicate, rejected.
CREATE TABLE IF NOT EXISTS quality_events (
    id          INTEGER PRIMARY KEY,
    station     TEXT,
    kind        TEXT    NOT NULL,
    detail      TEXT    NOT NULL,
    at          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS quality_events_at ON quality_events (at);

-- Public forecast for the station location (Open-Meteo), one row per fetch x hour.
CREATE TABLE IF NOT EXISTS forecasts (
    fetched_at        INTEGER NOT NULL,
    valid_ts          INTEGER NOT NULL,
    temperature       REAL,
    humidity          REAL,
    surface_pressure  REAL,
    precipitation     REAL,
    precip_probability REAL,
    PRIMARY KEY (fetched_at, valid_ts)
) WITHOUT ROWID;
"""

READING_FIELDS = ("t", "h", "p", "t_bmp", "light", "rain_a", "rain_wet", "vbat", "rssi", "fw", "mode")


def connect(path: str | Path) -> sqlite3.Connection:
    """Read-write connection for the ingest process. Creates the schema."""
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL; a power cut loses at most the last commit
    conn.executescript(SCHEMA)
    return conn


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    """Read-only connection for the API: a bug there can never modify data."""
    uri = f"file:{Path(path).as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn
