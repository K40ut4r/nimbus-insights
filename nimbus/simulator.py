"""A synthetic Nimbus station: contract-valid telemetry with believable weather physics.

Why it exists: the server, the ML models and the dashboard can all be built and
demoed before the real station (nimbus-station) is on the roof, and CI can test the
whole pipeline without hardware.

The weather is synthetic, but it follows the relationships the ML part will
learn from real data:
- a daily temperature cycle (cool at dawn, warm mid-afternoon), damped under cloud;
- low-pressure systems pass every few days, so pressure FALLS before and during rain;
- humidity rises at night and in rain; light follows the sun and drops under cloud;
- the rain plate wets quickly and dries slowly, like the real FC-37 sensor.

Usage:
    python -m nimbus.simulator --days 14 --csv data/sim.csv            # dataset
    python -m nimbus.simulator --mqtt localhost --user sim-1 --password "..." --interval 5  # live feed
    python -m nimbus.simulator --days 3 --svg docs/simulated-3-days.svg # README chart
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field

FIELDS = ["ts", "seq", "t", "h", "p", "t_bmp", "light", "rain_a", "rain_wet", "rssi", "fw", "mode"]


@dataclass
class Front:
    """A low-pressure system: a smooth dip in pressure centred on `centre_ts`."""

    centre_ts: float
    depth_hpa: float
    width_h: float

    def dip(self, ts: float) -> float:
        x = (ts - self.centre_ts) / 3600 / self.width_h
        return -self.depth_hpa * math.exp(-0.5 * x * x)


@dataclass
class StationSimulator:
    seed: int = 7
    start_ts: int = 1_798_000_000  # 2026-12-23 ~04:26 UTC
    interval_s: int = 300
    station: str = "sim-1"
    altitude_m: float = 50.0
    mean_temp_c: float = 14.0
    daily_swing_c: float = 6.0
    fw: str = "1.0.0"
    _rng: random.Random = field(init=False, repr=False)
    _fronts: list[Front] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)
        self._fronts = []
        self._next_front_ts = self.start_ts + self._rng.uniform(0.5, 2.0) * 86400
        self._p_walk = 0.0
        self._t_noise = 0.0
        self._rain_a = 0.0
        self._raining = False
        self._seq = 0

    # ---- weather model -------------------------------------------------
    def _schedule_fronts(self, ts: float) -> None:
        while self._next_front_ts < ts + 3 * 86400:
            self._fronts.append(
                Front(self._next_front_ts, self._rng.uniform(6, 16), self._rng.uniform(8, 16))
            )
            self._next_front_ts += self._rng.uniform(2.0, 5.0) * 86400

    def _pressure_anomaly(self, ts: float) -> float:
        return sum(f.dip(ts) for f in self._fronts)

    def readings(self) -> Iterator[dict]:
        """Infinite stream of contract-valid telemetry payloads."""
        rng = self._rng
        ts = float(self.start_ts)
        base_p = 1013.25 * (1 - 2.25577e-5 * self.altitude_m) ** 5.25588  # station pressure
        while True:
            self._schedule_fronts(ts)
            anomaly = self._pressure_anomaly(ts)
            tendency_3h = anomaly - self._pressure_anomaly(ts - 3 * 3600)  # hPa per 3 h
            self._p_walk = 0.995 * self._p_walk + rng.gauss(0, 0.05)
            p = base_p + anomaly + self._p_walk

            # cloud follows the depth of the low; rain needs cloud + falling/low pressure
            cloud = min(1.0, max(0.0, -anomaly / 10 + rng.gauss(0, 0.05)))
            rain_drive = (-tendency_3h - 0.8) * 0.6 + (cloud - 0.6) * 2.5
            p_start, p_stop = 0.08 * max(0.0, rain_drive), 0.06 + 0.25 * max(0.0, -rain_drive)
            if not self._raining and rng.random() < p_start:
                self._raining = True
            elif self._raining and rng.random() < p_stop:
                self._raining = False

            hour = (ts % 86400) / 3600  # UTC used as local solar time for the sim
            diurnal = math.sin(2 * math.pi * (hour - 9) / 24)
            self._t_noise = 0.97 * self._t_noise + rng.gauss(0, 0.08)
            t = self.mean_temp_c + self.daily_swing_c * diurnal * (1 - 0.6 * cloud)
            t += self._t_noise - (1.5 if self._raining else 0.0)

            sun = max(0.0, math.sin(math.pi * (hour - 6) / 12))
            light = sun * (1 - 0.75 * cloud) + rng.gauss(0, 0.01)

            h = 78 - 2.6 * (t - self.mean_temp_c) + 12 * cloud + (12 if self._raining else 0)
            h += rng.gauss(0, 1.2)

            if self._raining:
                self._rain_a = min(1.0, self._rain_a + rng.uniform(0.25, 0.5))
            else:
                self._rain_a *= 0.86  # dries slowly

            yield {
                "ts": int(ts),
                "seq": self._seq,
                "t": round(t, 1),
                "h": round(min(100.0, max(5.0, h)), 1),
                "p": round(p, 1),
                "t_bmp": round(t + 0.4 + rng.gauss(0, 0.1), 1),
                "light": round(min(1.0, max(0.0, light)), 3),
                "rain_a": round(self._rain_a, 3),
                "rain_wet": self._rain_a > 0.35,
                "rssi": int(rng.gauss(-62, 3)),
                "fw": self.fw,
                "mode": "always_on",
            }
            self._seq += 1
            ts += self.interval_s

    def splash(self) -> None:
        """Someone pours water on the rain plate: it is soaked, then dries as usual."""
        self._rain_a = 1.0

    def take(self, n: int) -> list[dict]:
        out, it = [], self.readings()
        for _ in range(n):
            out.append(next(it))
        return out


# ---- outputs -------------------------------------------------------------
def write_csv(rows: list[dict], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)


def publish_mqtt(
    sim: StationSimulator, host: str, port: int, user: str | None, password: str | None, speed: float
) -> None:
    import paho.mqtt.client as mqtt  # only needed for live mode

    from nimbus.contract import topic_for, validate

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"nimbus-{sim.station}")
    if user:
        client.username_pw_set(user, password)
    status = topic_for("status", sim.station)
    client.will_set(status, "offline", qos=1, retain=True)
    client.connect(host, port)
    client.loop_start()
    client.publish(status, "online", qos=1, retain=True)
    sim.start_ts = int(time.time())
    sim.__post_init__()
    was_wet = False
    try:
        for reading in sim.readings():
            assert not validate("telemetry", reading), validate("telemetry", reading)
            client.publish(topic_for("telemetry", sim.station), json.dumps(reading), qos=1)
            if reading["rain_wet"] and not was_wet:
                alert = {"ts": reading["ts"], "type": "rain_now", "source": "edge"}
                client.publish(topic_for("alert", sim.station), json.dumps(alert), qos=1)
            was_wet = reading["rain_wet"]
            print(json.dumps(reading), flush=True)
            time.sleep(sim.interval_s / speed)
    except KeyboardInterrupt:
        pass
    finally:
        client.publish(status, "offline", qos=1, retain=True)
        client.loop_stop()
        client.disconnect()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Simulated Nimbus station")
    ap.add_argument("--days", type=float, default=3)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--interval", type=int, default=300, help="seconds between readings")
    ap.add_argument("--station", default="sim-1")
    ap.add_argument("--csv", help="write a dataset instead of printing JSON lines")
    ap.add_argument("--svg", help="write a 3-panel preview chart")
    ap.add_argument("--mqtt", help="broker host: publish live (Ctrl+C to stop)")
    ap.add_argument("--port", type=int, default=1883)
    ap.add_argument("--user")
    ap.add_argument("--password")
    ap.add_argument("--speed", type=float, default=1.0, help="time acceleration in live mode")
    a = ap.parse_args(argv)

    sim = StationSimulator(seed=a.seed, interval_s=a.interval, station=a.station)
    if a.mqtt:
        publish_mqtt(sim, a.mqtt, a.port, a.user, a.password, a.speed)
        return 0
    rows = sim.take(int(a.days * 86400 / a.interval))
    if a.csv:
        write_csv(rows, a.csv)
    if a.svg:
        from nimbus.preview import render_svg

        with open(a.svg, "w", encoding="utf-8") as f:
            f.write(render_svg(rows))
    if not (a.csv or a.svg):
        for r in rows:
            sys.stdout.write(json.dumps(r) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
