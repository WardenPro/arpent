"""Lot 14: the BrightData credentials typed on the site, kept encrypted."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from arpent import brd, brd_secrets, budget, proxy_client, settings

# Low-entropy stand-ins: gitleaks would read realistic values as leaked keys.
KEY = "k" * 64
TOKEN = "t" * 20 + "3210"
RESI = "r" * 14


@pytest.fixture
def vault(monkeypatch):
    monkeypatch.setenv("ARPENT_SECRET_KEY", KEY)
    for name in brd_secrets.MANAGED:
        monkeypatch.delenv(name, raising=False)
    return brd_secrets.path()


def test_saved_values_round_trip_and_the_file_is_encrypted(vault):
    assert brd_secrets.update({"BRD_TOKEN": TOKEN, "BRD_ZONE": "unlocker1"}) == ["BRD_TOKEN", "BRD_ZONE"]
    assert brd_secrets.get("BRD_TOKEN") == TOKEN and brd_secrets.source("BRD_TOKEN") == "site"
    raw = vault.read_bytes()
    assert TOKEN.encode() not in raw and b"unlocker1" not in raw
    assert vault.stat().st_mode & 0o777 == 0o600
    assert not list(vault.parent.glob(".*.tmp"))  # the temporary file was renamed


def test_the_environment_wins_over_the_site(vault, monkeypatch):
    brd_secrets.update({"BRD_TOKEN": TOKEN})
    monkeypatch.setenv("BRD_TOKEN", "from-dotenv")
    assert brd_secrets.get("BRD_TOKEN") == "from-dotenv" and brd_secrets.source("BRD_TOKEN") == "env"
    monkeypatch.setenv("BRD_TOKEN", "")  # empty = unset, as in the dotenv loader
    assert brd_secrets.get("BRD_TOKEN") == TOKEN


def test_an_empty_string_clears_and_an_unchanged_value_is_not_reported(vault):
    brd_secrets.update({"BRD_TOKEN": TOKEN, "BRD_ZONE": "z"})
    assert brd_secrets.update({"BRD_TOKEN": "", "BRD_ZONE": "z"}) == ["BRD_TOKEN"]
    assert brd_secrets.get("BRD_TOKEN") is None and brd_secrets.get("BRD_ZONE") == "z"


def test_a_wrong_key_reads_as_empty_and_refuses_to_write(vault, monkeypatch):
    brd_secrets.update({"BRD_TOKEN": TOKEN})
    monkeypatch.setenv("ARPENT_SECRET_KEY", "another-key-that-is-long-enough-xx")
    assert brd_secrets.get("BRD_TOKEN") is None
    assert brd_secrets.stored() == ({}, False)
    with pytest.raises(brd_secrets.VaultError, match="ne s'ouvre pas"):
        brd_secrets.update({"BRD_ZONE": "z"})  # would wipe the token typed earlier
    monkeypatch.setenv("ARPENT_SECRET_KEY", KEY)
    assert brd_secrets.get("BRD_TOKEN") == TOKEN


def test_without_a_master_key_nothing_is_written(vault, monkeypatch):
    monkeypatch.setenv("ARPENT_SECRET_KEY", "short")
    assert not brd_secrets.ready()
    with pytest.raises(brd_secrets.VaultError, match="ARPENT_SECRET_KEY"):
        brd_secrets.update({"BRD_TOKEN": TOKEN})
    assert not vault.exists()


def test_unknown_names_are_refused(vault):
    with pytest.raises(brd_secrets.VaultError, match="inconnus"):
        brd_secrets.update({"ARPENT_MCP_TOKEN": "x"})


def test_a_change_by_another_process_is_seen_without_restart(vault):
    brd_secrets.update({"BRD_ZONE": "first"})
    assert brd_secrets.get("BRD_ZONE") == "first"
    # Another process (the API) rewrites the file: no cache flush here.
    f = brd_secrets._fernet()
    assert f is not None
    vault.write_bytes(f.encrypt(b'{"BRD_ZONE": "second-zone"}'))
    os.utime(vault, ns=(1, 1))
    assert brd_secrets.get("BRD_ZONE") == "second-zone"


def test_a_hint_never_gives_a_secret_away():
    assert brd_secrets.hint("BRD_TOKEN", TOKEN) == "…3210"
    assert brd_secrets.hint("BRD_TOKEN", "short") == "…"
    assert brd_secrets.hint("BRD_ZONE", "unlocker1") == "unlocker1"


def test_the_scrapers_read_the_site_values(vault):
    brd_secrets.update({
        "BRD_TOKEN": TOKEN, "BRD_ZONE": "u1", "BRD_CUSTOMER": "hl_abcd1234",
        "BRD_RESIDENTIAL_ZONE": "resi", "BRD_RESIDENTIAL_PASSWORD": RESI,
        "BRD_MAX_USD_PER_DAY": "2.5",
    })
    assert brd.is_enabled() and brd._token() == TOKEN and brd._zone() == "u1"
    cfg = proxy_client.ProxyConfig.from_env("residential")
    assert (cfg.customer, cfg.zone, cfg.password) == ("hl_abcd1234", "resi", RESI)
    assert budget.max_usd() == 2.5
    assert brd_secrets.backends() == {"unlocker": True, "residential": True, "datacenter": False}
    assert brd_secrets.search_ready()
    loaded = settings.load()
    assert loaded.unlocker_ready and loaded.residential_ready and loaded.brd_max_usd_per_day == 2.5


MANAGED_READ = re.compile(
    r"""(getenv|environ(\.get)?)\s*[(\[]\s*f?["']BRD_("""
    r"""TOKEN|ZONE|CUSTOMER|MAX_USD_PER_DAY|RESIDENTIAL_(ZONE|PASSWORD)|DATACENTER_(ZONE|PASSWORD)|\{)""")


def test_no_module_reads_a_managed_name_behind_the_vaults_back():
    """A forgotten `os.getenv("BRD_TOKEN")` would keep reading the old .env
    and silently ignore what the admin typed on the site."""
    root = Path(brd_secrets.__file__).parent
    offenders = [f"{p.relative_to(root)}:{n}" for p in root.rglob("*.py") if p.name != "brd_secrets.py"
                 for n, line in enumerate(p.read_text().splitlines(), 1) if MANAGED_READ.search(line)]
    assert offenders == []
