"""The broker ACL must match the contract: stations publish only their own data."""

from pathlib import Path

from nimbus.contract import load_contract

ROOT = Path(__file__).resolve().parents[1] / "gateway" / "mosquitto"


def acl_rules():
    rules, user = [], None
    for line in (ROOT / "acl").read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        words = line.split()
        if words[0] == "user":
            user = words[1]
        elif words[0] in ("topic", "pattern"):
            access, topic = (words[1], words[2]) if len(words) == 3 else ("readwrite", words[1])
            rules.append((words[0], user if words[0] == "topic" else "%u", access, topic))
    return rules


def can(rules, who, access, topic_template):
    for kind, user, acc, topic in rules:
        if kind == "pattern" and topic == topic_template.replace("{station}", "%u") and access in acc:
            if who != "nimbus-server":
                return True
        if (
            kind == "topic"
            and user == who
            and topic == topic_template.replace("{station}", "+")
            and access in acc
        ):
            return True
    return False


def test_station_publishes_its_own_topics_and_reads_config():
    rules = acl_rules()
    for kind, spec in load_contract()["topics"].items():
        if spec["from"] in ("station", "both"):
            assert can(rules, "node1", "write", spec["topic"]), kind
    assert can(rules, "node1", "read", load_contract()["topics"]["config"]["topic"])


def test_station_cannot_write_config_or_use_wildcards():
    rules = acl_rules()
    assert not can(rules, "node1", "write", "nimbus/{station}/config")
    station_rules = [r for r in rules if r[1] == "%u"]
    assert all("+" not in t and "#" not in t for *_, t in station_rules)


def test_server_reads_all_station_data_and_writes_config():
    rules = acl_rules()
    for kind in ("telemetry", "status", "alert"):
        assert can(rules, "nimbus-server", "read", f"nimbus/{{station}}/{kind}")
    assert can(rules, "nimbus-server", "write", "nimbus/{station}/config")


def test_broker_refuses_anonymous_clients():
    conf = (ROOT / "mosquitto.conf").read_text()
    assert "allow_anonymous false" in conf and "acl_file" in conf and "password_file" in conf
