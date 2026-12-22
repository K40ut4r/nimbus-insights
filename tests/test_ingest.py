"""Ingest rules, tested without a broker: topic + raw bytes + server time in, DB rows out."""

import json

import pytest

from nimbus import db
from nimbus.ingest import Ingestor
from nimbus.simulator import StationSimulator

NOW = 1_798_100_000


@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def reading(seq=1, ts=NOW - 60, **over):
    r = {
        "ts": ts,
        "seq": seq,
        "t": 14.6,
        "h": 71.2,
        "p": 1003.4,
        "light": 0.63,
        "rain_a": 0.02,
        "rain_wet": False,
        "rssi": -61,
        "fw": "0.1.0",
        "mode": "always_on",
    }
    r.update(over)
    return json.dumps(r).encode()


def count(conn, table, where="1"):
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}").fetchone()[0]


def test_valid_reading_is_stored(conn):
    out = Ingestor(conn).handle("nimbus/node1/telemetry", reading(t_bmp=15.1, vbat=4.02), NOW)
    assert out.stored and out.kind == "telemetry" and out.station == "node1"
    row = conn.execute("SELECT * FROM readings").fetchone()
    assert (row["t"], row["t_bmp"], row["vbat"], row["rain_wet"], row["received_at"]) == (
        14.6,
        15.1,
        4.02,
        0,
        NOW,
    )


def test_optional_fields_may_be_missing(conn):
    Ingestor(conn).handle("nimbus/node1/telemetry", reading(), NOW)
    row = conn.execute("SELECT t_bmp, vbat FROM readings").fetchone()
    assert (row["t_bmp"], row["vbat"]) == (None, None)


@pytest.mark.parametrize(
    "topic,payload,reason",
    [
        ("nimbus/node1/telemetry", reading(t=99), "t: 99"),
        ("nimbus/node1/telemetry", reading(rain_wet=1), "rain_wet: expected boolean"),
        ("nimbus/node1/telemetry", b"{not json", "not valid JSON"),
        ("nimbus/node1/telemetry", b"\xff\xfe", "not valid JSON/UTF-8"),
        ("nimbus/Node1/telemetry", reading(), "unknown topic"),
        ("weather/node1/telemetry", reading(), "unknown topic"),
        ("nimbus/node1/status", b"sleeping", "expected one of"),
    ],
)
def test_invalid_messages_are_rejected_and_recorded(conn, topic, payload, reason):
    out = Ingestor(conn).handle(topic, payload, NOW)
    assert not out.stored and out.events == ["rejected"]
    assert count(conn, "readings") == 0
    detail = conn.execute("SELECT detail FROM quality_events WHERE kind = 'rejected'").fetchone()[0]
    assert reason in detail


def test_reading_from_the_future_is_rejected(conn):
    out = Ingestor(conn).handle("nimbus/node1/telemetry", reading(ts=NOW + 3600), NOW)
    assert not out.stored and count(conn, "readings") == 0
    assert count(conn, "quality_events", "detail LIKE '%future%'") == 1


def test_qos1_duplicate_is_ignored_and_counted(conn):
    ing = Ingestor(conn)
    ing.handle("nimbus/node1/telemetry", reading(seq=5), NOW)
    out = ing.handle("nimbus/node1/telemetry", reading(seq=5), NOW)
    assert not out.stored and out.events == ["duplicate"]
    assert count(conn, "readings") == 1


def test_seq_gap_and_reset_are_flagged(conn):
    ing = Ingestor(conn)
    assert ing.handle("nimbus/node1/telemetry", reading(seq=1, ts=NOW - 300), NOW).events == []
    assert ing.handle("nimbus/node1/telemetry", reading(seq=2, ts=NOW - 240), NOW).events == []
    assert ing.handle("nimbus/node1/telemetry", reading(seq=5, ts=NOW - 60), NOW).events == ["seq_gap"]
    assert ing.handle("nimbus/node1/telemetry", reading(seq=0, ts=NOW), NOW).events == ["seq_reset"]
    gap = conn.execute("SELECT detail FROM quality_events WHERE kind = 'seq_gap'").fetchone()[0]
    assert gap.startswith("2 reading(s) missing")


def test_seq_tracking_survives_a_restart(conn):
    Ingestor(conn).handle("nimbus/node1/telemetry", reading(seq=7, ts=NOW - 120), NOW)
    out = Ingestor(conn).handle("nimbus/node1/telemetry", reading(seq=9, ts=NOW - 60), NOW)
    assert out.events == ["seq_gap"]


def test_stations_are_tracked_separately(conn):
    ing = Ingestor(conn)
    ing.handle("nimbus/node1/telemetry", reading(seq=10), NOW)
    assert ing.handle("nimbus/roof-2/telemetry", reading(seq=1), NOW).events == []


def test_status_is_upserted(conn):
    ing = Ingestor(conn)
    ing.handle("nimbus/node1/status", b"online", NOW - 10)
    ing.handle("nimbus/node1/status", b"offline", NOW)
    assert [tuple(r) for r in conn.execute("SELECT station, status, changed_at FROM station_status")] == [
        ("node1", "offline", NOW)
    ]


def test_alert_is_stored_once(conn):
    ing = Ingestor(conn)
    alert = json.dumps({"ts": NOW, "type": "rain_now", "source": "edge", "detail": "rain plate"}).encode()
    assert ing.handle("nimbus/node1/alert", alert, NOW).stored
    assert not ing.handle("nimbus/node1/alert", alert, NOW).stored
    assert count(conn, "alerts") == 1


def test_config_messages_are_ignored(conn):
    out = Ingestor(conn).handle("nimbus/node1/config", b'{"interval_s": 300}', NOW)
    assert not out.stored and count(conn, "quality_events") == 0


def test_a_simulated_day_ingests_cleanly(conn):
    rows = StationSimulator(seed=3, station="sim-1").take(288)
    ing = Ingestor(conn)
    outs = [ing.handle("nimbus/sim-1/telemetry", json.dumps(r).encode(), rows[-1]["ts"]) for r in rows]
    assert all(o.stored and o.events == [] for o in outs)
    assert count(conn, "readings") == 288
