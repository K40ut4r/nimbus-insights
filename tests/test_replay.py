import json
from pathlib import Path

import pytest

from nimbus.history import Row
from nimbus.predict import HOUR, LAGS, forecast_from
from nimbus.replay import AHEAD_H, BEFORE_H, PLAYED_H, main, record

N = BEFORE_H + PLAYED_H + AHEAD_H
T0 = 1_798_002_000


def pairs(n=N):
    was = [Row(T0 + i * HOUR, 15 + i % 24 / 4, 60 + i % 30, 1010 + i % 7, 0.0) for i in range(n)]
    return [(r, Row(r.ts, r.temperature + 1, r.humidity, r.pressure - 1, 0.0)) for r in was]


def test_records_the_last_week_with_what_happened_next():
    data = pairs(N + 50)
    out = record(data, "Here")
    assert len(out["hours"]) == N and out["hours"][-1]["ts"] == data[-1][0].ts
    assert len(out["predictions"]) == PLAYED_H
    assert out["predictions"][-1]["hours"][-1]["valid_ts"] == out["hours"][-1]["ts"]


def test_predictions_only_use_the_past():
    data = pairs()
    i = BEFORE_H + 10
    before = record(data, "Here")["predictions"][10]
    values = {
        name: {lag: getattr(data[i - lag][0], name) for lag in (0, *LAGS)}
        for name in ("temperature", "humidity", "pressure")
    }
    assert before == forecast_from(data[i][0].ts, values)
    changed = data[: i + 1] + [(Row(a.ts, 40.0, 5.0, 900.0, 9.0), b) for a, b in data[i + 1 :]]
    assert record(changed, "Here")["predictions"][10] == before


@pytest.mark.parametrize("broken", ["short", "gap", "missing"])
def test_refuses_incomplete_history(broken):
    data = pairs(N + 1)
    if broken == "short":
        data = data[2:]
    elif broken == "gap":
        del data[100]
    else:
        data[100] = (data[100][0], Row(data[100][0].ts, None, 60.0, 1000.0, 0.0))
    with pytest.raises(ValueError):
        record(data, "Here")


def test_command_without_history(tmp_path, capsys):
    args = ["--data", str(tmp_path), "--lat", "1", "--lon", "2", "--place", "X", "--out", str(tmp_path / "r")]
    assert main(args) == 1 and capsys.readouterr().err


def test_shipped_recording_is_complete():
    path = Path(__file__).parent.parent / "dashboard" / "replay.json"
    out = json.loads(path.read_text(encoding="utf-8"))
    assert len(out["hours"]) == N and len(out["predictions"]) == PLAYED_H
    assert "ERA5" in out["source"]
