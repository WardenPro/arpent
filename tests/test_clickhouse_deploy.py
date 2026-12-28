"""The `clickhouse` profile of deploy/compose.yml: what keeps a database engine
added to the stack from widening it (docs/THREAT_MODEL.md, T29).

Static: these read the file. That the container really starts so, refuses a
missing password and holds the limits was run by hand (docs/PLAN-CLICKHOUSE.md).
"""
from __future__ import annotations

from pathlib import Path
from xml.etree import ElementTree

import pytest
import yaml

from arpent.clickhouse import load

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))
SERVER = COMPOSE["services"]["clickhouse"]
LOADER = COMPOSE["services"]["clickhouse-load"]


def _xml(name: str) -> ElementTree.Element:
    return ElementTree.fromstring(COMPOSE["configs"][name]["content"])


USERS = _xml("clickhouse_users")


def test_clickhouse_is_reachable_from_the_compose_network_only():
    for service in (SERVER, LOADER):
        assert "ports" not in service and "network_mode" not in service
    # What listens besides HTTP and the native port is turned off.
    server = _xml("clickhouse_server")
    for port in ("mysql_port", "postgresql_port", "interserver_http_port"):
        assert server.find(port).attrib == {"remove": "remove"}, port


def test_it_only_runs_when_asked_for():
    assert SERVER["profiles"] == ["clickhouse"]
    # `up` with the profile on starts the server, never a load.
    assert LOADER["profiles"] == ["clickhouse-load"] and LOADER["restart"] == "no"
    for name, service in COMPOSE["services"].items():
        assert "clickhouse" not in service.get("depends_on", {}) or name == "clickhouse-load", name


def test_the_server_is_unprivileged_and_bounded():
    assert SERVER["user"] == "101:101"
    assert SERVER["cap_drop"] == ["ALL"]
    assert SERVER["security_opt"] == ["no-new-privileges:true"]
    limits = SERVER["deploy"]["resources"]["limits"]
    assert limits["memory"] == "${ARPENT_CLICKHOUSE_MEMORY:-2g}"
    assert limits["cpus"] == "${ARPENT_CLICKHOUSE_CPUS:-2}"
    assert SERVER["logging"] == COMPOSE["x-logging"]
    assert "@sha256:" in SERVER["image"]


def test_no_password_is_written_in_the_file():
    for user in USERS.find("users"):
        password = user.find("password")
        assert password.attrib == {"from_env": f"CLICKHOUSE_{user.tag.removeprefix('arpent_').upper()}_PASSWORD"}
        assert password.text is None
        assert user.find("password_sha256_hex") is None and user.find("no_password") is None
    assert "environment" not in LOADER
    assert SERVER["environment"] == {"CLICKHOUSE_DB": "arpent"}
    # Both come from a file the site's containers do not read.
    assert SERVER["env_file"] == [{"path": ".env.clickhouse", "required": False}]
    for name in ("api", "mcp", "worker"):
        assert COMPOSE["services"][name]["env_file"] == [{"path": ".env", "required": False}], name


def test_the_server_refuses_to_start_without_its_two_passwords():
    shell, flag, script = SERVER["entrypoint"]
    assert (shell, flag) == ("/bin/sh", "-c")
    lines = script.splitlines()
    # `$$`: compose would read a lone `$` as one of its own variables.
    assert lines[0] == ('if [ -z "$$CLICKHOUSE_READER_PASSWORD" ] || '
                        '[ -z "$$CLICKHOUSE_LOADER_PASSWORD" ]; then')
    assert lines[2].strip() == "exit 1" and lines[-1] == "exec /entrypoint.sh"


def test_the_site_can_only_read():
    reader = USERS.find("users/arpent_reader")
    assert [grant.text for grant in reader.find("grants")] == ["GRANT SELECT ON arpent.*"]
    assert reader.find("profile").text == "arpent_reader"
    profile = USERS.find("profiles/arpent_reader")
    assert profile.find("readonly").text == "2"
    # Its limits are ceilings a query cannot raise.
    for setting in ("max_execution_time", "max_memory_usage"):
        assert profile.find(f"constraints/{setting}/max").text == profile.find(setting).text, setting
    assert int(profile.find("max_execution_time").text) == 15
    assert int(profile.find("max_memory_usage").text) == 512 * 1024 * 1024


def test_the_loader_can_do_what_a_load_does_and_nothing_else():
    loader = USERS.find("users/arpent_loader")
    assert [grant.text for grant in loader.find("grants")] == [
        "GRANT SELECT, INSERT, CREATE TABLE, DROP TABLE, OPTIMIZE ON arpent.*"]
    assert [user.tag for user in USERS.find("users")] == ["arpent_reader", "arpent_loader"]


def test_the_loader_service_writes_with_the_loader_account():
    shell, flag, command = LOADER["command"]
    assert (shell, flag) == ("/bin/sh", "-c")
    assert command == ('ARPENT_CLICKHOUSE_URL=http://arpent_loader@clickhouse:8123/arpent '
                       'ARPENT_CLICKHOUSE_PASSWORD="$$CLICKHOUSE_LOADER_PASSWORD" '
                       f'exec python -m {load.__name__}')
    assert LOADER["depends_on"] == {"clickhouse": {"condition": "service_healthy"}}
    assert LOADER["read_only"] is True and LOADER["cap_drop"] == ["ALL"]
    assert LOADER["env_file"][-1] == {"path": ".env.clickhouse", "required": False}


@pytest.mark.parametrize("name", ["clickhouse_server", "clickhouse_users"])
def test_the_settings_travel_inside_the_compose_file(name):
    # A deploy copies compose.yml, Caddyfile and smoke.sh, no folder of XML.
    config = COMPOSE["configs"][name]
    assert set(config) == {"content"} and "$" not in config["content"]
    assert _xml(name).tag == "clickhouse"
    assert {"source": name, "target": f"/etc/clickhouse-server/{'users' if 'users' in name else 'config'}"
                                      ".d/arpent.xml"} in SERVER["configs"]
    assert not [v for v in SERVER["volumes"] if not v.startswith("clickhouse:")]
