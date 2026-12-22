"""Offline tests for the typed settings view."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from arpent import brd_secrets, settings
from arpent.settings import Settings


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for var in (
        "BRD_TOKEN", "BRD_CUSTOMER", "BRD_RESIDENTIAL_ZONE",
        "BRD_RESIDENTIAL_PASSWORD", "BRD_MAX_USD_PER_DAY", "DISPLAY", "HEADLESS",
        # conftest sets this for test isolation; it would otherwise mask the
        # shipped default this test is asserting.
        "CACHE_DISK_TTL_SECONDS", "CACHE_TTL_SECONDS", "ARPENT_CACHE_DB",
    ):
        monkeypatch.delenv(var, raising=False)


def make(**kw) -> Settings:
    # _env_file=None so a developer's real .env cannot leak into the assertions.
    return Settings(_env_file=None, **kw)


def test_unlocker_needs_a_token():
    assert not make().unlocker_ready
    assert make(brd_token="x").unlocker_ready


def test_residential_needs_all_three_parts():
    assert not make(brd_customer="hl_1").residential_ready
    assert not make(brd_customer="hl_1", brd_residential_zone="z").residential_ready
    assert make(
        brd_customer="hl_1", brd_residential_zone="z", brd_residential_password="p",
    ).residential_ready


def test_browser_needs_a_display_unless_headless():
    assert not make().browser_ready
    assert make(display=":99").browser_ready
    assert make(headless=True).browser_ready


def test_half_configured_proxy_is_reported():
    """The failure this catches: BRD_CUSTOMER set, zone forgotten — the
    proxy silently never engages and every scrape falls back."""
    problems = make(brd_customer="hl_1").problems()
    assert any("residential zone" in p for p in problems)


def test_orphan_zone_is_reported():
    problems = make(brd_residential_zone="z").problems()
    assert any("BRD_CUSTOMER" in p for p in problems)


def test_missing_dvf_is_reported(tmp_path):
    problems = make(dvf_db_path=tmp_path / "nope.duckdb").problems()
    assert any("DVF" in p for p in problems)


def test_no_usable_backend_is_reported():
    assert any("no usable scrape backend" in p for p in make().problems())


def test_a_working_setup_reports_no_backend_problem(tmp_path):
    db = tmp_path / "dvf.duckdb"
    db.write_bytes(b"x")
    problems = make(brd_token="t", display=":99", dvf_db_path=db).problems()
    assert problems == []


def test_describe_lists_live_backends(tmp_path):
    db = tmp_path / "dvf.duckdb"
    db.write_bytes(b"x")
    text = make(brd_token="t", display=":99", dvf_db_path=db,
                brd_max_usd_per_day=2.5).describe()
    assert "unlocker" in text and "browser" in text
    assert "$2.50/day" in text
    assert "dvf=yes" in text


def test_describe_says_no_cap_when_unset():
    assert "no cap" in make().describe()


def test_describe_says_when_the_dvf_base_is_missing(tmp_path):
    assert " dvf=no " in make(dvf_db_path=tmp_path / "nope.duckdb").describe()


def test_env_vars_are_read(monkeypatch):
    monkeypatch.setenv("BRD_TOKEN", "from-env")
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "7.5")
    cfg = Settings(_env_file=None)
    assert cfg.brd_token == "from-env"
    assert cfg.brd_max_usd_per_day == 7.5


@pytest.fixture
def no_site_values(tmp_path, monkeypatch):
    """`load()` with nothing saved on the site and BRD_ZONE left to the files."""
    monkeypatch.setenv("ARPENT_SECRETS_FILE", str(tmp_path / "none.secret"))
    monkeypatch.delenv("BRD_ZONE", raising=False)
    monkeypatch.delenv("ARPENT_ENV_FILE", raising=False)
    return tmp_path


def test_load_reads_the_env_file_named_by_arpent_env_file(no_site_values, monkeypatch):
    elsewhere = no_site_values / "conf" / "prod.env"
    elsewhere.parent.mkdir()
    elsewhere.write_text("BRD_ZONE=from-named-file\n", encoding="utf-8")
    # A .env in the working directory must not be the one read.
    (no_site_values / ".env").write_text("BRD_ZONE=from-dotenv\n", encoding="utf-8")
    monkeypatch.chdir(no_site_values)
    monkeypatch.setenv("ARPENT_ENV_FILE", str(elsewhere))
    assert settings.load().brd_zone == "from-named-file"


def test_load_falls_back_to_the_dotenv_of_the_working_directory(no_site_values, monkeypatch):
    (no_site_values / ".env").write_text("BRD_ZONE=from-dotenv\n", encoding="utf-8")
    monkeypatch.chdir(no_site_values)
    assert settings.load().brd_zone == "from-dotenv"


def test_load_prefers_environment_then_site_then_custom_file(monkeypatch, tmp_path):
    env = tmp_path / "custom.env"
    env.write_text("BRD_MAX_USD_PER_DAY=1.5\nCACHE_TTL_SECONDS=90\n", encoding="utf-8")
    monkeypatch.setenv("ARPENT_ENV_FILE", str(env))
    monkeypatch.setattr(brd_secrets, "stored", lambda: ({"BRD_MAX_USD_PER_DAY": "2.5"}, True))
    cfg = settings.load()
    assert cfg.cache_ttl_seconds == 90
    assert cfg.brd_max_usd_per_day == 2.5
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "3.5")
    assert settings.load().brd_max_usd_per_day == 3.5
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "invalid")
    with pytest.raises(ValidationError):
        settings.load()


def test_configured_paths_expand_the_home_directory():
    cfg = make(arpent_cache_db="~/cache/listings.db", dvf_db_path="~/dvf.duckdb")
    assert "~" not in str(cfg.arpent_cache_db)
    assert "~" not in str(cfg.dvf_db_path)


def test_unknown_env_vars_do_not_break_startup(monkeypatch):
    monkeypatch.setenv("SOMETHING_ELSE_ENTIRELY", "1")
    assert Settings(_env_file=None) is not None


def test_defaults_match_the_documented_ones():
    cfg = make()
    assert cfg.cache_ttl_seconds == 600
    assert cfg.cache_disk_ttl_seconds == 3600
    assert cfg.brd_proxy_port == 44445
    assert cfg.brd_unlocker_usd_per_req == 0.0015
    assert cfg.brd_proxy_usd_per_gb == 8.40
