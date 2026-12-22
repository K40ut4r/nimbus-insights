"""The simulator is only useful if its data is contract-valid AND physically sensible,
because the ML pipeline is developed against it before real data exists."""

from itertools import pairwise
from statistics import mean

import pytest

from nimbus.contract import validate
from nimbus.preview import render_svg
from nimbus.simulator import StationSimulator, main

DAY = 288  # readings per day at 5-minute intervals


@pytest.fixture(scope="module")
def two_weeks():
    return StationSimulator(seed=7).take(14 * DAY)


def test_every_reading_is_contract_valid(two_weeks):
    bad = [(r["seq"], validate("telemetry", r)) for r in two_weeks if validate("telemetry", r)]
    assert bad == []


def test_sequence_and_timestamps(two_weeks):
    assert [r["seq"] for r in two_weeks] == list(range(len(two_weeks)))
    steps = {b["ts"] - a["ts"] for a, b in pairwise(two_weeks)}
    assert steps == {300}


def test_deterministic_for_a_seed():
    assert StationSimulator(seed=3).take(50) == StationSimulator(seed=3).take(50)
    assert StationSimulator(seed=3).take(50) != StationSimulator(seed=4).take(50)


def test_afternoons_are_warmer_than_nights(two_weeks):
    hour = lambda r: (r["ts"] % 86400) // 3600  # noqa: E731
    afternoon = mean(r["t"] for r in two_weeks if 13 <= hour(r) <= 16)
    night = mean(r["t"] for r in two_weeks if 2 <= hour(r) <= 5)
    assert afternoon - night > 3


def test_it_rains_sometimes_but_not_always(two_weeks):
    wet = mean(r["rain_wet"] for r in two_weeks)
    assert 0.03 < wet < 0.5, wet


def test_pressure_falls_before_rain(two_weeks):
    """The signal the rain classifier will learn: 3 h pressure tendency before rain onsets."""
    by_seq = {r["seq"]: r for r in two_weeks}
    onsets = [r for prev, r in pairwise(two_weeks) if r["rain_wet"] and not prev["rain_wet"]]
    tendencies = [r["p"] - by_seq[r["seq"] - 36]["p"] for r in onsets if r["seq"] >= 36]
    assert len(tendencies) >= 3
    assert mean(tendencies) < -0.5, tendencies


def test_light_is_zero_at_night(two_weeks):
    night = [r["light"] for r in two_weeks if (r["ts"] % 86400) // 3600 in (0, 1, 2, 3)]
    assert max(night) < 0.05


def test_preview_svg_renders(two_weeks):
    svg = render_svg(two_weeks[: 3 * DAY])
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    assert "SIMULATED" in svg


def test_cli_writes_csv(tmp_path):
    out = tmp_path / "sim.csv"
    assert main(["--days", "1", "--csv", str(out)]) == 0
    lines = out.read_text().splitlines()
    assert lines[0].startswith("ts,seq,t,h,p") and len(lines) == DAY + 1
