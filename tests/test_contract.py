import pytest

from nimbus.contract import load_contract, parse_topic, topic_for, validate


def good():
    return dict(load_contract()["example"]["payload"])


def test_contract_example_is_valid():
    assert validate("telemetry", good()) == []


def test_missing_required_field():
    p = good()
    del p["p"]
    assert validate("telemetry", p) == ["p: missing (required)"]


def test_optional_field_may_be_absent():
    p = good()
    del p["t_bmp"]
    assert validate("telemetry", p) == []


@pytest.mark.parametrize(
    "field,value,needle",
    [
        ("t", 75.0, "above maximum"),
        ("h", -1, "below minimum"),
        ("p", 500, "below minimum"),
        ("seq", True, "expected integer"),  # bool must not pass as int
        ("t", "14.6", "expected number"),
        ("t", float("nan"), "expected number"),
        ("rain_wet", 1, "expected boolean"),
        ("mode", "turbo", "not in"),
        ("fw", "v1", "does not match"),
    ],
)
def test_rejects_bad_values(field, value, needle):
    p = good()
    p[field] = value
    problems = validate("telemetry", p)
    assert len(problems) == 1 and needle in problems[0], problems


def test_unknown_fields_allowed_unless_strict():
    p = good() | {"uv": 3.2}
    assert validate("telemetry", p) == []
    assert validate("telemetry", p, strict=True) == ["uv: unknown field"]


def test_status_and_alert_payloads():
    assert validate("status", "online") == []
    assert validate("status", "sleeping") != []
    assert validate("alert", {"ts": 1798000000, "type": "rain_now", "source": "edge"}) == []
    assert validate("alert", {"ts": 1798000000, "type": "rain_now", "source": "edge", "p": 1.5}) != []


def test_topics_roundtrip():
    assert topic_for("telemetry", "node1") == "nimbus/node1/telemetry"
    assert parse_topic("nimbus/node1/telemetry") == ("node1", "telemetry")
    assert parse_topic("nimbus/node1/config") == ("node1", "config")
    assert parse_topic("nimbus/Bad_ID/telemetry") is None
    assert parse_topic("other/node1/telemetry") is None
    with pytest.raises(ValueError):
        topic_for("telemetry", "../etc")
