import json

import pytest
from fastapi.testclient import TestClient

from nimbus import db
from nimbus.api import create_app
from nimbus.demo import STATION, BoardLink, DemoStation, add_board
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


# ---------------------------------------------------------------- the virtual board
@pytest.fixture
def board(tmp_path):
    page = tmp_path / "board"
    page.mkdir()
    (page / "index.html").write_text("the board", encoding="utf-8")
    link = BoardLink(tmp_path / "demo.db", NOW)
    app = create_app(tmp_path / "demo.db", clock=link.now, rate_per_min=6000, burst=500)
    add_board(app, link, page)
    return link, TestClient(app)


def reading(ts, seq=0, **changes):
    body = {"ts": ts, "seq": seq, "t": 18.0, "h": 60.0, "p": 1010.0, "light": 0.6, "rain_a": 0.0}
    body |= {"rain_wet": False, "rssi": -59, "fw": "0.2.0", "mode": "always_on"} | changes
    return [f"nimbus/{STATION}/telemetry", json.dumps(body)]


def post(client, started, clock, *messages):
    body = {"session": started["session"], "clock": clock, "messages": list(messages)}
    return client.post("/link", json=body)


def test_board_starts_where_the_history_ends(board):
    link, client = board
    started = client.post("/link/start", json={}).json()
    assert started["clock"] % 86400 == 11 * 3600
    now = client.get("/now").json()
    assert not now["reading"]["rain_wet"] and now["age_s"] == 300
    assert started["weather"]["p"] == now["reading"]["p"]
    assert client.get("/board/").text == "the board" and "/board/?link" in client.get("/both").text


def test_board_messages_reach_the_api_even_an_hour_later(board):
    _, client = board
    started = client.post("/link/start", json={}).json()
    ts = started["clock"]
    alert = {
        "ts": ts + 3600,
        "type": "rain_forecast",
        "p": 0.53,
        "source": "edge",
        "detail": "edge model 1.0.0",
    }
    hour = [reading(ts + 60 * i, i) for i in range(61)]
    sent = post(client, started, ts + 3600, *hour, [f"nimbus/{STATION}/alert", json.dumps(alert)])
    assert sent.json() == {"stored": 62}
    assert client.get("/now").json()["reading"]["ts"] == ts + 3600
    assert client.get("/predict").json()["made_at"] == ts + 3600
    assert client.get("/alerts").json()["alerts"] == [alert]


def test_board_gets_no_special_treatment(board):
    _, client = board
    started = client.post("/link/start", json={}).json()
    ts = started["clock"]
    other = ["nimbus/node1/telemetry", reading(ts)[1]]
    assert post(client, started, ts, reading(ts, h=140.0), reading(ts + 3600), other).json() == {"stored": 0}
    assert client.get("/health").json()["rejected_24h"] == 2


def test_restarting_the_board_starts_afresh_and_silences_the_old_one(board):
    _, client = board
    old = client.post("/link/start", json={}).json()
    alert = [
        f"nimbus/{STATION}/alert",
        json.dumps({"ts": old["clock"], "type": "rain_now", "source": "edge"}),
    ]
    post(client, old, old["clock"] + 7200, reading(old["clock"] + 7200), alert)
    new = client.post("/link/start", json={}).json()
    assert client.get("/now").json()["age_s"] == 300
    assert client.get("/alerts").json()["alerts"] == []
    assert post(client, old, old["clock"] + 60, reading(old["clock"] + 60)).status_code == 409
    assert post(client, new, new["clock"], reading(new["clock"])).json() == {"stored": 1}


def test_other_websites_cannot_write(board):
    _, client = board
    assert client.post("/link/start", content="{}", headers={"content-type": "text/plain"}).status_code == 415
    ask = {"origin": "https://example.com", "access-control-request-method": "POST"}
    assert client.options("/link/start", headers=ask).status_code == 400
