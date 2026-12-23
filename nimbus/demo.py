"""The whole project on one laptop: no station, no Raspberry Pi, no broker, no internet.

    python -m nimbus.demo

A simulated station feeds the real pipeline (contract validation, SQLite, API, dashboard) with
eight days of history and then a reading every few seconds. Type a letter, then Enter:

    w  pour water on the rain sensor
    x  send an impossible reading (140 % humidity), to show that it is refused
    o  unplug the station, or plug it back in
    q  quit

The station is called sim-1, so the dashboard always says that the data is simulated. The database
is temporary: every run starts fresh.
"""

from __future__ import annotations

import argparse
import json
import queue
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path

from nimbus import db
from nimbus.contract import topic_for
from nimbus.ingest import Ingestor, Outcome
from nimbus.simulator import StationSimulator

STATION = "sim-1"
SEED = 2  # it rains twice during the past week, and it is dry now
HISTORY_DAYS = 8
HISTORY_STEP_S = 300
DASHBOARD = Path(__file__).parent.parent / "dashboard"


class DemoStation:
    """A simulated station plugged directly into ingest, as if its messages came from the broker."""

    def __init__(self, ingestor: Ingestor, interval_s: int, now: int):
        self.ingestor = ingestor
        self.online = True
        self.was_wet = False
        self.sim = StationSimulator(
            seed=SEED, station=STATION, interval_s=HISTORY_STEP_S, start_ts=now - HISTORY_DAYS * 86400
        )
        self.readings = self.sim.readings()
        self.last: dict = {}
        self.send("status", "online", now)
        for _ in range(HISTORY_DAYS * 86400 // HISTORY_STEP_S):
            self.last = next(self.readings)
            self.send("telemetry", self.last, now)
        self.was_wet = self.last["rain_wet"]
        self.sim.interval_s = interval_s

    def send(self, kind: str, body: dict | str, now: int) -> Outcome:
        payload = body if isinstance(body, str) else json.dumps(body)
        return self.ingestor.handle(topic_for(kind, STATION), payload.encode(), now)

    def tick(self, now: int) -> str:
        if not self.online:
            return ""
        self.last = next(self.readings) | {"ts": now}
        self.send("telemetry", self.last, now)
        wet, self.was_wet = self.last["rain_wet"] and not self.was_wet, self.last["rain_wet"]
        if wet:
            self.send("alert", {"ts": now, "type": "rain_now", "source": "edge"}, now)
            return "rain sensor wet: alert sent"
        return ""

    def command(self, letter: str, now: int) -> str:
        if letter == "w":
            if not self.online:
                return "the station is unplugged: type o first"
            self.sim.splash()
            return self.tick(now) or "the rain sensor was already wet"
        if letter == "x":
            out = self.send("telemetry", self.last | {"ts": now, "h": 140.0}, now)
            return "accepted?!" if out.stored else "refused by the contract, nothing stored"
        if letter == "o":
            self.online = not self.online
            self.send("status", "online" if self.online else "offline", now)
            return "station plugged in" if self.online else "station unplugged"
        return "type w, x, o or q"


def run_station(path: Path, interval_s: int, commands: queue.Queue, ready: threading.Event) -> None:
    """Everything that writes stays in this thread: a SQLite connection belongs to one thread."""
    conn = db.connect(path)
    try:
        station = DemoStation(Ingestor(conn), interval_s, int(time.time()))
        station.tick(int(time.time()))
        ready.set()
        due = time.monotonic() + interval_s
        while True:
            try:
                letter = commands.get(timeout=max(0.0, due - time.monotonic()))
            except queue.Empty:
                message = station.tick(int(time.time()))
                due = time.monotonic() + interval_s
            else:
                if letter is None:
                    return
                message = station.command(letter, int(time.time()))
            if message:
                print(f"{time.strftime('%H:%M:%S')}  {message}", flush=True)
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    import uvicorn

    from nimbus.api import create_app

    ap = argparse.ArgumentParser(description="Run the whole project on this computer, with a fake station")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--interval", type=int, default=10, help="seconds between readings")
    ap.add_argument("--lan", action="store_true", help="let phones on the same Wi-Fi open the page")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args(argv)
    if a.interval < 1:
        ap.error("--interval must be at least 1")

    with tempfile.TemporaryDirectory(prefix="nimbus-demo-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "demo.db"
        commands: queue.Queue = queue.Queue()
        ready = threading.Event()
        worker = threading.Thread(target=run_station, args=(path, a.interval, commands, ready), daemon=True)
        worker.start()
        while not ready.wait(0.2):
            if not worker.is_alive():
                return 1  # its error is already on screen

        app = create_app(path, dashboard=DASHBOARD)
        host = "0.0.0.0" if a.lan else "127.0.0.1"
        server = uvicorn.Server(uvicorn.Config(app, host=host, port=a.port, log_level="warning"))

        def keyboard() -> None:
            for line in sys.stdin:
                letter = line.strip().lower()
                if letter == "q":
                    server.should_exit = True
                    return
                if letter:
                    commands.put(letter)

        def open_page() -> None:
            while not server.started:
                time.sleep(0.1)
            url = f"http://localhost:{a.port}"
            print(f"Dashboard:             {url}\nReal week, replayed:   {url}/?replay")
            print("w = water on the rain sensor   x = impossible reading   o = unplug/plug   q = quit")
            if not a.no_browser:
                webbrowser.open(url)

        for job in (keyboard, open_page):
            threading.Thread(target=job, daemon=True).start()
        try:
            server.run()
        except KeyboardInterrupt:
            pass
        finally:
            commands.put(None)
            worker.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
