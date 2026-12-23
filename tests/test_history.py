import urllib.error
from datetime import date
from urllib.parse import parse_qs, urlparse

import pytest

from nimbus import history
from nimbus.history import HOUR, SOURCES, VARIABLES, download, load, load_pairs, midnight

LAT, LON = 33.5731, -7.5898
D = date.fromisoformat


class FakeApi:
    """Answers like Open-Meteo: one value per hour between start_date and end_date."""

    def __init__(self, offset=0.0):
        self.calls, self.offset = [], offset

    def __call__(self, url):
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        self.calls.append((q["start_date"], q["end_date"]))
        times = list(range(midnight(D(q["start_date"])), midnight(D(q["end_date"])) + 24 * HOUR, HOUR))
        hourly = {name: [10.0 + self.offset] * len(times) for name in q["hourly"].split(",")}
        return {
            "hourly": {"time": times, **hourly},
            "hourly_units": {name: unit for name, (_, unit) in VARIABLES.items()},
        }


def get(tmp_path, api, start, end, source="archive"):
    return download(tmp_path, source, LAT, LON, D(start), D(end), fetch=api, sleep=lambda _: None)


@pytest.mark.parametrize("source", SOURCES)
def test_url(source):
    url = history.build_url(source, LAT, LON, D("2024-01-01"), D("2024-12-31"))
    q = parse_qs(urlparse(url).query)
    assert url.startswith(SOURCES[source])
    assert "surface_pressure" in q["hourly"][0] and "pressure_msl" not in q["hourly"][0]
    assert q["timezone"] == ["UTC"] and q["timeformat"] == ["unixtime"]


def test_archive_is_pinned_to_era5_so_it_is_not_the_forecast_model():
    def models(source):
        url = history.build_url(source, LAT, LON, D("2024-01-01"), D("2024-12-31"))
        return parse_qs(urlparse(url).query).get("models")

    assert models("archive") == ["era5_seamless"]
    assert models("forecast") is None


def test_one_request_and_one_file_per_year(tmp_path):
    api = FakeApi()
    assert get(tmp_path, api, "2023-12-30", "2025-01-02") == 3
    assert api.calls == [
        ("2023-12-30", "2023-12-31"),
        ("2024-01-01", "2024-12-31"),
        ("2025-01-01", "2025-01-02"),
    ]
    rows = load(tmp_path, "archive", LAT, LON)
    assert len(rows) == (2 + 366 + 2) * 24  # 2024 is a leap year
    assert all(b.ts - a.ts == HOUR for a, b in zip(rows, rows[1:], strict=False))


def test_second_run_makes_no_request(tmp_path):
    get(tmp_path, FakeApi(), "2023-01-01", "2024-03-01")
    api = FakeApi()
    assert get(tmp_path, api, "2023-01-01", "2024-03-01") == 0
    assert get(tmp_path, api, "2023-06-01", "2024-02-01") == 0  # a narrower range is covered too
    assert api.calls == []


def test_later_end_only_refetches_the_unfinished_year(tmp_path):
    get(tmp_path, FakeApi(), "2023-01-01", "2024-03-01")
    api = FakeApi()
    assert get(tmp_path, api, "2023-01-01", "2024-03-08") == 1
    assert api.calls == [("2024-01-01", "2024-03-08")]


def test_extending_never_drops_saved_hours(tmp_path):
    get(tmp_path, FakeApi(), "2024-01-01", "2024-02-01")
    api = FakeApi()
    get(tmp_path, api, "2024-01-20", "2024-03-01")
    assert api.calls == [("2024-01-01", "2024-03-01")]


def test_csv_round_trip_keeps_missing_values(tmp_path):
    rows = [history.Row(0, 12.3, 80.0, 1015.2, 0.0), history.Row(HOUR, None, 81.0, None, 0.1)]
    history.write_csv(tmp_path / "x.csv", rows)
    assert history.read_csv(tmp_path / "x.csv") == rows


def corrupt(change):
    def fetch(url):
        payload = FakeApi()(url)
        change(payload)
        return payload

    return fetch


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["hourly"]["time"].pop(5),  # an hour is missing
        lambda p: p["hourly"]["surface_pressure"].pop(),
        lambda p: p["hourly_units"].update(temperature_2m="°F"),
        lambda p: p["hourly"].update(precipitation=[None] * 48),
    ],
    ids=["missing-hour", "ragged", "wrong-unit", "all-null"],
)
def test_bad_answers_are_refused_and_not_saved(tmp_path, change):
    with pytest.raises(ValueError):
        get(tmp_path, corrupt(change), "2024-01-01", "2024-01-02")
    assert list(tmp_path.rglob("*.csv")) == []


def flaky(errors):
    api, left = FakeApi(), list(errors)

    def fetch(url):
        if left:
            raise left.pop(0)
        return api(url)

    return fetch


def http_error(code):
    return urllib.error.HTTPError("http://x", code, "error", None, None)


def test_temporary_errors_are_retried(tmp_path):
    api = flaky([urllib.error.URLError("dns"), http_error(429), http_error(503)])
    assert get(tmp_path, api, "2024-01-01", "2024-01-01") == 1


def test_retries_are_bounded(tmp_path):
    with pytest.raises(urllib.error.URLError):
        get(tmp_path, flaky([urllib.error.URLError("dns")] * history.ATTEMPTS), "2024-01-01", "2024-01-01")


def test_bad_request_is_not_retried(tmp_path):
    with pytest.raises(urllib.error.HTTPError):
        get(tmp_path, flaky([http_error(400)]), "2024-01-01", "2024-01-01")


def test_pairs_match_hours_present_in_both(tmp_path):
    get(tmp_path, FakeApi(), "2024-01-01", "2024-01-03")
    get(tmp_path, FakeApi(offset=1.5), "2024-01-02", "2024-01-04", source="forecast")
    pairs = load_pairs(tmp_path, LAT, LON)
    assert len(pairs) == 2 * 24
    assert pairs[0][0].ts == pairs[0][1].ts == midnight(D("2024-01-02"))
    assert all(said.temperature - was.temperature == 1.5 for was, said in pairs)


def test_load_without_files_says_what_to_run(tmp_path):
    with pytest.raises(FileNotFoundError, match="python -m nimbus.history"):
        load(tmp_path, "archive", LAT, LON)


def test_cli_refuses_days_that_may_still_change(tmp_path):
    with pytest.raises(SystemExit):
        history.main(["--lat", "1", "--lon", "1", "--out", str(tmp_path), "--end", "2999-01-01"])
