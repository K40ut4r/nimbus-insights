"""MQTT -> contract validation -> SQLite.

`Ingestor.handle()` is pure apart from the database: it takes a topic, the raw payload
bytes and the server time, so every rule here is unit-tested without a broker.
`run()` wires it to a real Mosquitto with paho-mqtt.

Rules:
- every message is validated against the shared contract; anything invalid is
  recorded in `quality_events` (kind "rejected") with the reason, never stored as data;
- a reading stamped more than 10 min in the future is rejected (station clock wrong);
- QoS 1 can deliver a message twice: the primary key drops the copy ("duplicate");
- `seq` must go up by one: a jump is a "seq_gap" (readings lost), going back is a
  "seq_reset" (the station rebooted).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

from nimbus import db
from nimbus.contract import parse_topic, validate

log = logging.getLogger("nimbus.ingest")

FUTURE_TOLERANCE_S = 600
SUBSCRIPTIONS = ("nimbus/+/telemetry", "nimbus/+/status", "nimbus/+/alert")


@dataclass
class Outcome:
    stored: bool
    kind: str | None = None  # telemetry / status / alert
    station: str | None = None
    events: list[str] = field(default_factory=list)


class Ingestor:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.last_seq: dict[str, tuple[int, int]] = {}  # station -> (ts, seq) of the newest reading
        for row in conn.execute(
            "SELECT station, ts, seq FROM readings r "
            "WHERE ts = (SELECT MAX(ts) FROM readings WHERE station = r.station)"
        ):
            self.last_seq[row["station"]] = (row["ts"], row["seq"])

    # ------------------------------------------------------------------ public
    def handle(self, topic: str, payload: bytes, now: int | None = None) -> Outcome:
        now = int(time.time()) if now is None else now
        parsed = parse_topic(topic)
        if parsed is None:
            return self._reject(None, now, f"unknown topic {topic!r}")
        station, kind = parsed
        if kind == "config":
            return Outcome(False, kind, station)  # our own message, not data

        try:
            text = payload.decode("utf-8")
            body: Any = text if kind == "status" else json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            return self._reject(station, now, f"{kind}: not valid JSON/UTF-8 ({e.__class__.__name__})")

        problems = validate(kind, body)
        if problems:
            return self._reject(station, now, f"{kind}: " + "; ".join(problems))

        with self.conn:
            if kind == "telemetry":
                return self._telemetry(station, body, now)
            if kind == "status":
                self.conn.execute(
                    "INSERT INTO station_status (station, status, changed_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(station) DO UPDATE SET "
                    "status = excluded.status, changed_at = excluded.changed_at",
                    (station, body, now),
                )
                return Outcome(True, kind, station)
            return self._alert(station, body, now)

    # ----------------------------------------------------------------- helpers
    def _telemetry(self, station: str, r: dict, now: int) -> Outcome:
        if r["ts"] > now + FUTURE_TOLERANCE_S:
            return self._reject(station, now, f"telemetry: ts {r['ts']} is {r['ts'] - now} s in the future")
        values = [r.get(f) for f in db.READING_FIELDS]
        values[db.READING_FIELDS.index("rain_wet")] = int(r["rain_wet"])
        cur = self.conn.execute(
            f"INSERT OR IGNORE INTO readings (station, ts, seq, {', '.join(db.READING_FIELDS)}, received_at) "
            f"VALUES (?, ?, ?, {', '.join('?' * len(db.READING_FIELDS))}, ?)",
            (station, r["ts"], r["seq"], *values, now),
        )
        if cur.rowcount == 0:
            self._event(station, "duplicate", f"seq {r['seq']} ts {r['ts']}", now)
            return Outcome(False, "telemetry", station, ["duplicate"])

        events: list[str] = []
        prev = self.last_seq.get(station)
        if prev is not None and r["ts"] >= prev[0]:
            gap = r["seq"] - prev[1]
            if gap > 1:
                events.append("seq_gap")
                self._event(station, "seq_gap", f"{gap - 1} reading(s) missing after seq {prev[1]}", now)
            elif gap <= 0:
                events.append("seq_reset")
                self._event(station, "seq_reset", f"seq {prev[1]} -> {r['seq']} (station rebooted)", now)
        if prev is None or r["ts"] >= prev[0]:
            self.last_seq[station] = (r["ts"], r["seq"])
        return Outcome(True, "telemetry", station, events)

    def _alert(self, station: str, a: dict, now: int) -> Outcome:
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO alerts (station, ts, type, p, source, detail, received_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (station, a["ts"], a["type"], a.get("p"), a["source"], a.get("detail"), now),
        )
        return Outcome(cur.rowcount == 1, "alert", station, [] if cur.rowcount else ["duplicate"])

    def _event(self, station: str | None, kind: str, detail: str, now: int) -> None:
        self.conn.execute(
            "INSERT INTO quality_events (station, kind, detail, at) VALUES (?, ?, ?, ?)",
            (station, kind, detail[:500], now),
        )

    def _reject(self, station: str | None, now: int, reason: str) -> Outcome:
        log.warning("rejected: %s", reason)
        with self.conn:
            self._event(station, "rejected", reason, now)
        return Outcome(False, None, station, ["rejected"])


# ---------------------------------------------------------------------- MQTT
def run(host: str, port: int, db_path: str, user: str | None, password: str | None) -> None:
    import paho.mqtt.client as mqtt

    ingestor = Ingestor(db.connect(db_path))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="nimbus-ingest", clean_session=False)
    if user:
        client.username_pw_set(user, password)
    client.reconnect_delay_set(min_delay=1, max_delay=60)

    def on_connect(c, _userdata, _flags, reason_code, _props):
        if reason_code.is_failure:
            log.error("broker refused the connection: %s", reason_code)
            return
        c.subscribe([(t, 1) for t in SUBSCRIPTIONS])
        log.info("connected to %s:%d, subscribed to %s", host, port, ", ".join(SUBSCRIPTIONS))

    def on_message(_c, _userdata, msg):
        out = ingestor.handle(msg.topic, msg.payload)
        if out.events:
            log.info("%s %s: %s", out.station, out.kind, ", ".join(out.events))

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect(host, port, keepalive=30)
    client.loop_forever(retry_first_connection=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Nimbus ingest: MQTT -> SQLite")
    ap.add_argument("--host", default=os.environ.get("NIMBUS_MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("NIMBUS_MQTT_PORT", "1883")))
    ap.add_argument("--db", default=os.environ.get("NIMBUS_DB", "data/nimbus.db"))
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.makedirs(os.path.dirname(args.db) or ".", exist_ok=True)
    # Credentials come from the environment only, never from the command line (visible in `ps`).
    run(
        args.host,
        args.port,
        args.db,
        os.environ.get("NIMBUS_MQTT_USER"),
        os.environ.get("NIMBUS_MQTT_PASSWORD"),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
