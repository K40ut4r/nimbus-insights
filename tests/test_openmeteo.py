from urllib.parse import parse_qs, urlparse

import pytest

from nimbus import db
from nimbus.openmeteo import HOURLY, MIN_INTERVAL_S, ForecastCache, build_url, parse

T0 = 1_798_000_000


def fake_payload(n=3):
    return {
        "hourly": {
            "time": [T0 + i * 3600 for i in range(n)],
            "temperature_2m": [10.0 + i for i in range(n)],
            "relative_humidity_2m": [80] * n,
            "surface_pressure": [1001.5] * n,
            "precipitation": [0.0] * n,
            "precipitation_probability": [20] * n,
        }
    }


def test_url_asks_for_surface_pressure_in_unix_time():
    q = parse_qs(urlparse(build_url(33.5731, -7.5898)).query)
    assert q["hourly"] == [",".join(HOURLY)]
    assert "surface_pressure" in q["hourly"][0] and "pressure_msl" not in q["hourly"][0]
    assert q["timeformat"] == ["unixtime"] and q["latitude"] == ["33.5731"]


def test_parse_rows():
    rows = parse(fake_payload())
    assert rows[0] == (T0, 10.0, 80, 1001.5, 0.0, 20)
    assert len(rows) == 3


def test_parse_rejects_ragged_arrays():
    p = fake_payload()
    p["hourly"]["temperature_2m"].pop()
    with pytest.raises(ValueError):
        parse(p)


def test_cache_calls_the_api_at_most_every_15_minutes(tmp_path):
    calls = []

    def fetch(url):
        calls.append(url)
        return fake_payload()

    cache = ForecastCache(db.connect(tmp_path / "f.db"), 33.57, -7.59, fetch=fetch)
    assert cache.refresh(T0) is True
    assert cache.refresh(T0 + 60) is False
    assert cache.refresh(T0 + MIN_INTERVAL_S - 1) is False
    assert cache.refresh(T0 + MIN_INTERVAL_S) is True
    assert len(calls) == 2
    assert cache.conn.execute("SELECT COUNT(DISTINCT fetched_at) FROM forecasts").fetchone()[0] == 2


def test_cache_survives_a_restart(tmp_path):
    path = tmp_path / "f.db"
    ForecastCache(db.connect(path), 1, 1, fetch=lambda _: fake_payload()).refresh(T0)
    calls = []
    again = ForecastCache(db.connect(path), 1, 1, fetch=lambda u: calls.append(u) or fake_payload())
    assert again.refresh(T0 + 60) is False and calls == []
