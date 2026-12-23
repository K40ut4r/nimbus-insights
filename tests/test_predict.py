import json
from datetime import date

import numpy as np
import pytest
from fastapi.testclient import TestClient

from ml import baselines, station_model
from ml.baselines import to_series
from nimbus import db
from nimbus.api import create_app
from nimbus.history import Row, midnight
from nimbus.ingest import Ingestor
from nimbus.predict import HOUR, LAGS, MODEL_FILE, features, load_model, past_values, predict
from nimbus.simulator import StationSimulator

T0 = midnight(date(2026, 12, 20)) + 15 * HOUR


def fill(path, hours=30, skip=()):
    """Simulated readings every 5 min up to T0, except those `skip` hours before it."""
    conn = db.connect(path)
    sim = StationSimulator(seed=3, station="node1", start_ts=T0 - hours * HOUR, interval_s=300)
    ingestor = Ingestor(conn)
    for r in sim.take(hours * 12 + 1):
        if not any(abs(T0 - lag * HOUR - r["ts"]) <= 1200 for lag in skip):
            assert ingestor.handle("nimbus/node1/telemetry", json.dumps(r).encode(), T0).stored
    return conn


def client(path):
    return TestClient(create_app(path, clock=lambda: T0 + 60))


def test_lags_are_the_training_lags():
    assert LAGS == baselines.LAGS


def test_inputs_are_built_exactly_as_in_training():
    rng = np.random.default_rng(0)
    rows = [Row(T0 + i * HOUR, *map(float, rng.normal(20, 5, 3)), 0.0) for i in range(40)]
    s = to_series([(r, r) for r in rows])
    trained = baselines.features(s, station_model.INPUTS)
    for i in (24, 39):
        values = {
            name: {lag: getattr(rows[i - lag], name) for lag in (0, *LAGS)} for name in station_model.INPUTS
        }
        np.testing.assert_allclose(features(rows[i].ts, values), trained[i], atol=1e-9)


def test_shipped_model_is_complete():
    m = load_model()
    assert {(x["target"], x["horizon_h"]) for x in m["models"]} == {
        (t, h) for t in ("temperature", "pressure") for h in (1, 2, 3)
    }
    n = len(features(0, {name: dict.fromkeys((0, *LAGS), 1.0) for name in m["inputs"]}))
    assert all(len(x["weights"]) == len(x["mean"]) == len(x["scale"]) == n for x in m["models"])


def test_model_trained_on_other_inputs_is_refused(tmp_path):
    other = json.loads(MODEL_FILE.read_text(encoding="utf-8")) | {"lags": [1, 2]}
    (tmp_path / "m.json").write_text(json.dumps(other), encoding="utf-8")
    with pytest.raises(ValueError, match="other inputs"):
        load_model(tmp_path / "m.json")


def test_past_values_average_the_readings_around_each_hour(tmp_path):
    conn = fill(tmp_path / "a.db")
    values = past_values(conn, "node1", T0)
    around = [
        r["t"] for r in conn.execute("SELECT ts, t FROM readings") if abs(r["ts"] - (T0 - 6 * HOUR)) <= 600
    ]
    assert len(around) == 5 and values["temperature"][6] == pytest.approx(np.mean(around))


def test_predict_is_plausible(tmp_path):
    out = predict(fill(tmp_path / "a.db"), "node1")
    assert [h["valid_ts"] - T0 for h in out["hours"]] == [HOUR, 2 * HOUR, 3 * HOUR]
    assert all(-10 < h["temperature"] < 45 and 950 < h["pressure"] < 1060 for h in out["hours"])


@pytest.mark.parametrize("missing", [{"hours": 20}, {"skip": (6,)}])
def test_no_prediction_without_the_last_24_hours(tmp_path, missing):
    assert predict(fill(tmp_path / "a.db", **missing), "node1") is None


def test_endpoint_compares_with_the_public_forecast(tmp_path):
    conn = fill(tmp_path / "a.db")
    with conn:
        conn.executemany(
            "INSERT INTO forecasts VALUES (?, ?, ?, 70, ?, 0, 0)",
            [(T0, T0 - 1800 + i * HOUR, 10.0 + i, 1000.0 + i) for i in range(6)],
        )
    body = client(tmp_path / "a.db").get("/predict").json()
    assert body["ready"] and body["station"] == "node1" and body["made_at"] == T0
    # T0 + 1 h falls halfway between two forecast hours
    assert body["hours"][0]["public"] == {"temperature": 11.5, "pressure": 1001.5}


def test_endpoint_without_a_public_forecast(tmp_path):
    fill(tmp_path / "a.db")
    body = client(tmp_path / "a.db").get("/predict").json()
    assert body["ready"] and body["hours"][0]["public"] is None


def test_endpoint_says_when_history_is_too_short(tmp_path):
    fill(tmp_path / "a.db", hours=5)
    r = client(tmp_path / "a.db").get("/predict")
    assert r.status_code == 200 and r.json() == {"station": "node1", "ready": False, "hours": []}


def test_unknown_station_is_404(tmp_path):
    fill(tmp_path / "a.db", hours=1)
    assert client(tmp_path / "a.db").get("/predict?station=nope").status_code == 404
