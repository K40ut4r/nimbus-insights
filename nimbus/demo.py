"""The whole project on one laptop: no station, no Raspberry Pi, no broker, no internet.

    python -m nimbus.demo

A simulated station feeds the real pipeline (contract validation, SQLite, API, dashboard) with
eight days of history and then a reading every few seconds. Type a letter, then Enter:

    w  pour water on the rain sensor
    x  send an impossible reading (140 % humidity), to show that it is refused
    o  unplug the station, or plug it back in
    q  quit

With `--board`, the readings come from the virtual board of the nimbus-station repository instead: the
real ESP32 firmware, running in a web page. Both pages open side by side (see `BoardLink`).

The station is called sim-1, so the dashboard always says that the data is simulated. The database
is temporary: every run starts fresh.
"""

from __future__ import annotations

import argparse
import json
import queue
import secrets
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from typing import Annotated

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

from nimbus import db
from nimbus.api import create_app, mount_page
from nimbus.contract import topic_for
from nimbus.ingest import Ingestor, Outcome
from nimbus.simulator import StationSimulator

STATION = "sim-1"
SEED = 2  # it rains twice during the past week, and it is dry now
HISTORY_DAYS = 8
HISTORY_STEP_S = 300
DASHBOARD = Path(__file__).parent.parent / "dashboard"
BOARD = Path(__file__).parent.parent.parent / "nimbus-station" / "firmware" / "sim" / "web"
SIDE_BY_SIDE = Path(__file__).parent / "side_by_side.html"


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


class BoardLink:
    """Receives what the virtual board publishes, in place of the MQTT broker.

    The board always starts at 11:00 UTC and can skip an hour in a few seconds, so the server follows the
    board's clock. Every start of the board brings back the same eight days of history.
    """

    def __init__(self, path: Path, today: float):
        self.path = path
        self.start_ts = int(today // 86400) * 86400 + 11 * 3600
        self.lock = threading.Lock()
        self.session = ""
        self.set_clock(self.start_ts)
        conn = db.connect(path)
        try:
            last = DemoStation(Ingestor(conn), HISTORY_STEP_S, self.start_ts).last
        finally:
            conn.close()
        self.weather = {key: last[key] for key in ("t", "h", "p", "light")}

    def set_clock(self, ts: float) -> None:
        self.seen = (ts, time.monotonic())

    def now(self) -> float:
        ts, at = self.seen
        return ts + time.monotonic() - at

    def start(self) -> dict:
        """A board starts: forget what the previous one sent. The newest board is the only one heard."""
        with self.lock:
            conn = db.connect(self.path)
            try:
                with conn:
                    conn.execute("DELETE FROM readings WHERE ts >= ?", (self.start_ts,))
                    for table in ("alerts", "quality_events", "station_status"):
                        conn.execute(f"DELETE FROM {table}")
            finally:
                conn.close()
            self.session = secrets.token_hex(8)
            self.set_clock(self.start_ts)
            return {"session": self.session, "clock": self.start_ts, "weather": self.weather}

    def receive(self, session: str, clock: float, messages: list[tuple[str, str]]) -> list[Outcome] | None:
        """Hands the messages to the real ingest. None if another board has started since."""
        with self.lock:
            if not self.session or session != self.session:
                return None
            self.set_clock(clock)
            if not messages:
                return []
            conn = db.connect(self.path)
            try:
                ingestor = Ingestor(conn)
                # As the broker's ACL does: a station only writes under its own name
                return [
                    ingestor.handle(topic, payload.encode(), int(clock))
                    if topic.startswith(f"nimbus/{STATION}/")
                    else Outcome(False)
                    for topic, payload in messages
                ]
            finally:
                conn.close()


def add_board(app: FastAPI, link: BoardLink, board: Path) -> None:
    def check(request: Request) -> None:
        # Only a page of this server, on this computer. Another website can't send JSON here without
        # asking first (CORS), and the API's CORS rules only allow GET.
        if not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient"):
            raise HTTPException(403, "the board only works on the computer that runs the demo")
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(415, "JSON only")

    @app.post("/link/start", include_in_schema=False)
    def start(request: Request):
        check(request)
        return link.start()

    @app.post("/link", include_in_schema=False)
    def receive(
        request: Request,
        session: Annotated[str, Body(max_length=32)],
        clock: Annotated[float, Body(ge=0, le=4e9)],
        messages: Annotated[list[tuple[str, str]], Body(max_length=500)],
    ):
        check(request)
        outcomes = link.receive(session, clock, messages)
        if outcomes is None:
            raise HTTPException(409, "another board has started")
        for (topic, payload), outcome in zip(messages, outcomes, strict=True):
            if outcome.kind == "alert" or not outcome.stored:
                print(f"{topic}  {payload}  {'stored' if outcome.stored else 'refused'}", flush=True)
        return {"stored": sum(o.stored for o in outcomes)}

    @app.get("/both", include_in_schema=False)
    def both():
        return FileResponse(SIDE_BY_SIDE)

    mount_page(app, "/board", board)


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
    ap = argparse.ArgumentParser(description="Run the whole project on this computer, with a fake station")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--interval", type=int, default=10, help="seconds between readings")
    ap.add_argument("--lan", action="store_true", help="let phones on the same Wi-Fi open the page")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument(
        "--board",
        type=Path,
        nargs="?",
        const=BOARD,
        help="use the virtual ESP32 of nimbus-station (default: the copy next to this repository)",
    )
    a = ap.parse_args(argv)
    if a.interval < 1:
        ap.error("--interval must be at least 1")
    if a.board and not (a.board / "nimbus.wasm").is_file():
        ap.error(
            f"no virtual board in {a.board}. Next to this repository, run: "
            "git clone https://github.com/Aya04LA/nimbus-station"
        )

    with tempfile.TemporaryDirectory(prefix="nimbus-demo-", ignore_cleanup_errors=True) as folder:
        path = Path(folder) / "demo.db"
        commands: queue.Queue = queue.Queue()
        ready = threading.Event()
        worker = threading.Thread(target=run_station, args=(path, a.interval, commands, ready), daemon=True)
        if a.board:
            link = BoardLink(path, time.time())
            # Skipping an hour sends a lot at once, and only this computer is asking
            app = create_app(path, clock=link.now, rate_per_min=6000, burst=500)
            add_board(app, link, a.board)
            mount_page(app, "/", DASHBOARD)
        else:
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
                if letter and a.board:
                    print("use the buttons of the virtual board, or q to quit", flush=True)
                elif letter:
                    commands.put(letter)

        def open_page() -> None:
            while not server.started:
                time.sleep(0.1)
            url = f"http://localhost:{a.port}"
            print(f"Dashboard:             {url}\nReal week, replayed:   {url}/?replay")
            if a.board:
                url += "/both"
                print(f"Board and dashboard:   {url}\nq = quit", flush=True)
            else:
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
            if worker.ident:
                worker.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
