import pytest
from fastapi.testclient import TestClient

from nimbus import db
from nimbus.api import create_app
from nimbus.demo import STATION, DemoStation
from nimbus.ingest import Ingestor

NOW = 1_798_030_000


@pytest.fixture
def demo(tmp_path):
    conn = db.connect(tmp_path / "demo.db")
    station = DemoStation(Ingestor(conn), 10, NOW)
    station.tick(NOW)
    clock = {"now": NOW}
    client = TestClient(create_app(tmp_path / "demo.db", clock=lambda: clock["now"]))
    yield station, client, clock, conn
    conn.close()


def test_starts_with_history_and_a_forecast(demo):
    _, client, _, _ = demo
    now = client.get("/now").json()
    assert now["station"] == STATION and now["age_s"] == 0 and not now["reading"]["rain_wet"]
    assert client.get("/predict").json()["ready"]
    assert client.get("/health").json()["rejected_24h"] == 0


def test_water_wets_the_sensor_at_once_and_it_dries(demo):
    station, client, clock, conn = demo
    clock["now"] = NOW + 3
    assert "alert sent" in station.command("w", NOW + 3)
    assert client.get("/now").json()["reading"]["rain_wet"]
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE type = 'rain_now'").fetchone()[0] == 1
    for i in range(1, 13):
        station.tick(NOW + 3 + 10 * i)
    assert not station.last["rain_wet"]


def test_impossible_reading_is_refused(demo):
    station, client, _, _ = demo
    before = client.get("/now").json()["reading"]
    assert station.command("x", NOW + 1).startswith("refused")
    assert client.get("/now").json()["reading"] == before
    assert client.get("/health").json()["rejected_24h"] == 1


def test_unplugged_station_goes_silent_then_returns(demo):
    station, client, _, _ = demo
    station.command("o", NOW + 1)
    assert client.get("/now").json()["status"]["status"] == "offline"
    station.tick(NOW + 20)
    assert "unplugged" in station.command("w", NOW + 21)
    assert client.get("/now").json()["reading"]["ts"] == NOW
    station.command("o", NOW + 30)
    station.tick(NOW + 31)
    assert client.get("/now").json()["reading"]["ts"] == NOW + 31


def test_unknown_letter(demo):
    assert "type" in demo[0].command("z", NOW)
