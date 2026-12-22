"""Validate MQTT topics and payloads against contract/nimbus-contract.json.

The contract is shared with nimbus-station (the ESP32 firmware). Every message the
server stores must pass `validate`; anything else is logged and counted, never kept.
Standard library only, so the gateway runs anywhere a Raspberry Pi runs Python.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

CONTRACT_PATH = Path(__file__).resolve().parents[1] / "contract" / "nimbus-contract.json"


@lru_cache(maxsize=1)
def load_contract(path: Path = CONTRACT_PATH) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def topic_for(kind: str, station: str) -> str:
    """topic_for("telemetry", "node1") -> "nimbus/node1/telemetry"."""
    contract = load_contract()
    if not re.fullmatch(contract["station_id"]["pattern"], station):
        raise ValueError(f"invalid station id {station!r}")
    return contract["topics"][kind]["topic"].replace("{station}", station)


def parse_topic(topic: str) -> tuple[str, str] | None:
    """'nimbus/node1/telemetry' -> ('node1', 'telemetry'); None if it isn't a contract topic."""
    contract = load_contract()
    for kind, spec in contract["topics"].items():
        pattern = re.escape(spec["topic"]).replace(re.escape("{station}"), "(?P<station>[^/]+)")
        m = re.fullmatch(pattern, topic)
        if m and re.fullmatch(contract["station_id"]["pattern"], m["station"]):
            return m["station"], kind
    return None


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "boolean":
        return isinstance(value, bool)
    if isinstance(value, bool):  # bool is an int subclass in Python: never accept it as a number
        return False
    if expected == "integer":
        return isinstance(value, int)
    if expected == "number":
        return isinstance(value, (int, float)) and value == value  # rejects NaN
    if expected == "string":
        return isinstance(value, str)
    raise ValueError(f"unknown contract type {expected!r}")


def validate(kind: str, payload: Any, *, strict: bool = False) -> list[str]:
    """Return a list of human-readable problems; an empty list means the payload is valid.

    Unknown fields are allowed by default (a newer station may send optional fields we
    don't know yet: a minor contract bump). `strict=True` reports them too.
    """
    spec = load_contract()["payloads"][kind]
    if "_text" in spec:  # plain-text payload, e.g. status
        rule = spec["_text"]
        if not isinstance(payload, str) or payload not in rule.get("enum", [payload]):
            return [f"{kind}: expected one of {rule.get('enum')}, got {payload!r}"]
        return []
    if not isinstance(payload, dict):
        return [f"{kind}: payload must be a JSON object"]

    problems: list[str] = []
    for field, rule in spec.items():
        if field not in payload:
            if rule.get("required"):
                problems.append(f"{field}: missing (required)")
            continue
        value = payload[field]
        if not _type_ok(value, rule["type"]):
            problems.append(f"{field}: expected {rule['type']}, got {type(value).__name__}")
            continue
        if "min" in rule and value < rule["min"]:
            problems.append(f"{field}: {value} below minimum {rule['min']}")
        if "max" in rule and value > rule["max"]:
            problems.append(f"{field}: {value} above maximum {rule['max']}")
        if "enum" in rule and value not in rule["enum"]:
            problems.append(f"{field}: {value!r} not in {rule['enum']}")
        if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
            problems.append(f"{field}: {value!r} does not match {rule['pattern']}")
    if strict:
        problems += [f"{f}: unknown field" for f in payload if f not in spec]
    return problems
