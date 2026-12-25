import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from nimbus import db
from nimbus.api import RateLimiter, create_app
from nimbus.ingest import Ingestor
from nimbus.simulator import StationSimulator

DAY = 288


@pytest.fixture(scope="module")
def filled_db(tmp_path_factory):
    path = tmp_path_factory.mktemp("api") / "nimbus.db"
    conn = db.connect(path)
    rows = StationSimulator(seed=5, station="node1").take(2 * DAY)
    ing = Ingestor(conn)
    for r in rows:
        ing.handle("nimbus/node1/telemetry", json.dumps(r).encode(), rows[-1]["ts"])
    ing.handle("nimbus/node1/status", b"online", rows[-1]["ts"])
    ing.handle("nimbus/node1/telemetry", b"{broken", rows[-1]["ts"])  # one rejected message
    last = rows[-1]["ts"]
    conn.executemany(
        "INSERT INTO forecasts VALUES (?, ?, ?, ?, ?, ?, ?)",
        [(last - 600, last - 3600 + h * 3600, 12.0 + h, 80.0, 1001.0, 0.0, 10.0) for h in range(48)],
    )
    conn.commit()
    conn.close()
    return path, last


@pytest.fixture
def client(filled_db):
    path, last = filled_db
    return TestClient(create_app(path, rate_per_min=10_000, burst=10_000, clock=lambda: last + 30))


def test_now_returns_latest_reading_and_forecast(client, filled_db):
    _, last = filled_db
    body = client.get("/now").json()
    assert body["station"] == "node1"
    assert body["reading"]["ts"] == last
    assert body["age_s"] == 30 and body["stale"] is False
    assert isinstance(body["reading"]["rain_wet"], bool)
    assert "received_at" not in body["reading"]
    assert body["status"]["status"] == "online"
    assert body["public_forecast"]["valid_ts"] <= last + 30


def test_unknown_station_is_404(client):
    assert client.get("/now", params={"station": "nope-1"}).status_code == 404


def test_station_id_is_validated(client):
    assert client.get("/now", params={"station": "x'; DROP TABLE readings;--"}).status_code == 422


def test_history_is_bucketed_and_bounded(client):
    body = client.get("/history", params={"hours": 48}).json()
    assert body["bucket_s"] == 48 * 3600 // 600
    assert 0 < len(body["points"]) <= 600
    ts = [p["ts"] for p in body["points"]]
    assert ts == sorted(ts)
    assert sum(p["n"] for p in body["points"]) == 2 * DAY
    assert client.get("/history", params={"hours": 0}).status_code == 422
    assert client.get("/history", params={"hours": 10_000}).status_code == 422


def test_history_short_window_keeps_raw_resolution(client):
    body = client.get("/history", params={"hours": 1}).json()
    assert body["bucket_s"] == 60
    assert all(p["n"] == 1 for p in body["points"])  # 5-min readings, 1-min buckets


def test_forecast_returns_upcoming_hours(client, filled_db):
    _, last = filled_db
    body = client.get("/forecast", params={"hours": 6}).json()
    assert body["source"] == "open-meteo"
    assert all(last + 30 - 3600 <= h["valid_ts"] < last + 30 + 6 * 3600 for h in body["hours"])


def test_stations_lists_status(client):
    [s] = client.get("/stations").json()
    assert s["station"] == "node1" and s["readings"] == 2 * DAY and s["status"] == "online"


def test_health_reports_freshness_and_rejections(client):
    body = client.get("/health").json()
    assert body["ok"] is True and body["db"] == "ok"
    assert body["rejected_24h"] == 1
    assert body["stations"]["node1"]["age_s"] == 30


def test_health_is_not_ok_when_data_is_stale(filled_db):
    path, last = filled_db
    c = TestClient(create_app(path, clock=lambda: last + 3600))
    assert c.get("/health").json()["ok"] is False
    assert c.get("/now").json()["stale"] is True


def test_missing_database_is_503(tmp_path):
    c = TestClient(create_app(tmp_path / "missing.db"))
    assert c.get("/health").status_code == 503
    assert c.get("/now").status_code == 503


def test_api_is_read_only(filled_db):
    path, _ = filled_db
    c = TestClient(create_app(path))
    assert c.post("/now").status_code == 405
    with pytest.raises(Exception, match="readonly"):
        db.connect_readonly(path).execute("DELETE FROM readings")


def test_rate_limit_returns_429_with_retry_after(filled_db):
    path, _ = filled_db
    c = TestClient(create_app(path, rate_per_min=60, burst=3))
    codes = [c.get("/stations").status_code for _ in range(5)]
    assert codes == [200, 200, 200, 429, 429]
    r = c.get("/stations")
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1


def test_rate_limiter_refills_over_time():
    t = [0.0]
    rl = RateLimiter(rate_per_min=60, burst=2, clock=lambda: t[0])
    assert [rl.allow("a")[0] for _ in range(3)] == [True, True, False]
    assert rl.allow("b")[0]  # other clients are unaffected
    t[0] += 1.0  # one token per second at 60/min
    assert rl.allow("a")[0] and not rl.allow("a")[0]


def test_dashboard_is_served_next_to_the_api(tmp_path):
    folder = Path(__file__).parent.parent / "dashboard"
    client = TestClient(create_app(tmp_path / "none.db", dashboard=folder))
    page = client.get("/")
    assert page.status_code == 200 and "Nimbus" in page.text
    assert client.get("/app.js").headers["content-type"].startswith("text/javascript")
    assert client.get("/health").status_code == 503  # still the API, not a file
    assert client.get("/../pyproject.toml").status_code == 404


def test_api_works_without_the_dashboard(tmp_path):
    client = TestClient(create_app(tmp_path / "none.db", dashboard=tmp_path / "missing"))
    assert client.get("/").status_code == 404


def test_alerts_newest_first(filled_db, tmp_path):
    _, last = filled_db
    path = tmp_path / "alerts.db"
    conn = db.connect(path)
    ing = Ingestor(conn)
    reading = StationSimulator(seed=5, station="node1").take(1)[0] | {"ts": last}
    ing.handle("nimbus/node1/telemetry", json.dumps(reading).encode(), last)
    for ts, kind in [(last - 90_000, "rain_now"), (last - 60, "rain_forecast"), (last, "rain_now")]:
        ing.handle(
            "nimbus/node1/alert", json.dumps({"ts": ts, "type": kind, "source": "edge"}).encode(), last
        )
    conn.close()
    api = TestClient(create_app(path, clock=lambda: last))
    assert [a["type"] for a in api.get("/alerts").json()["alerts"]] == ["rain_now", "rain_forecast"]
    assert len(api.get("/alerts?limit=1").json()["alerts"]) == 1
    assert len(api.get("/alerts?hours=48").json()["alerts"]) == 3
    assert api.get("/alerts?station=node9").status_code == 404
