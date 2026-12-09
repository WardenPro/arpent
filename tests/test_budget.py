"""Offline tests for the BrightData session budget circuit breaker."""
from __future__ import annotations

import pytest

from mcp_scraper import budget


@pytest.fixture(autouse=True)
def clean_budget(monkeypatch):
    budget.reset()
    monkeypatch.delenv("BRD_MAX_USD_PER_SESSION", raising=False)
    yield
    budget.reset()


def test_no_ceiling_by_default():
    assert budget.max_usd() is None
    budget.add_unlocker_request(10_000)
    budget.check()  # must not raise, whatever was spent


def test_unlocker_requests_are_priced():
    budget.add_unlocker_request(1000)
    assert budget.spent_usd() == pytest.approx(1000 * budget.UNLOCKER_USD_PER_REQUEST)


def test_proxy_bytes_are_priced_per_gb():
    budget.add_proxy_bytes("residential", 1_073_741_824)  # exactly 1 GiB
    assert budget.spent_usd() == pytest.approx(budget.PROXY_USD_PER_GB)


def test_both_transports_share_one_ceiling(monkeypatch):
    """A proxy-only run and an unlocker-only run must hit the same limit."""
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "1.00")
    budget.add_proxy_bytes("residential", 1_073_741_824 // 10)  # ~$0.84
    budget.check()  # still under
    budget.add_unlocker_request(200)  # +$0.30 → over $1.00
    with pytest.raises(budget.BudgetExceeded):
        budget.check()


def test_check_blocks_at_the_ceiling_not_after(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "0.0015")
    budget.check()
    budget.add_unlocker_request(1)  # spend now == ceiling
    with pytest.raises(budget.BudgetExceeded):
        budget.check()


def test_zero_and_blank_mean_unlimited(monkeypatch):
    for raw in ("0", "", "   "):
        monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", raw)
        assert budget.max_usd() is None


def test_garbage_ceiling_blocks_paid_fetches(monkeypatch):
    # A typo in .env must not silently turn a budget into unlimited spend.
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "five dollars")
    with pytest.raises(budget.BudgetExceeded, match="finite non-negative"):
        budget.check()
    assert "finite non-negative" in budget.snapshot()["config_error"]


def test_exceeded_message_names_the_env_var_and_the_escape_hatch(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "0.001")
    budget.add_unlocker_request(1)
    with pytest.raises(budget.BudgetExceeded) as exc:
        budget.check()
    msg = str(exc.value)
    assert "BRD_MAX_USD_PER_DAY" in msg
    assert "browser" in msg  # the free fallback


def test_snapshot_reports_remaining_and_exceeded(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "1.00")
    budget.add_unlocker_request(100)  # $0.15
    snap = budget.snapshot()
    assert snap["unlocker_billable_requests"] == 100
    assert snap["max_usd_per_day"] == 1.00
    assert snap["remaining_usd"] == pytest.approx(0.85)
    assert snap["exceeded"] is False


def test_snapshot_without_ceiling_has_no_remaining():
    snap = budget.snapshot()
    assert snap["max_usd_per_day"] is None
    assert snap["remaining_usd"] is None
    assert snap["exceeded"] is False


def test_proxy_bytes_tracked_per_zone():
    budget.add_proxy_bytes("residential", 100)
    budget.add_proxy_bytes("datacenter", 50)
    budget.add_proxy_bytes("residential", 25)
    assert budget.proxy_bytes_by_zone() == {"residential": 125, "datacenter": 50}


def test_snapshot_zone_dict_is_a_copy():
    budget.add_proxy_bytes("residential", 10)
    budget.snapshot()["proxy_bytes_by_zone"]["residential"] = 999_999
    assert budget.proxy_bytes_by_zone()["residential"] == 10


# ---------------------------------------------------------- persistence

def test_usage_survives_a_restart():
    """THE reason for the ledger: an MCP server restarts every client
    session, so an in-memory counter could never cap a day's spend."""
    budget.add_unlocker_request(40)
    budget.add_proxy_bytes("residential", 5_000_000)
    before = budget.spent_usd()

    budget.reset(persisted=False)          # simulate a process restart
    assert budget.session_usd() == 0       # this process did nothing yet
    assert budget.spent_usd() == pytest.approx(before)  # the day remembers


def test_ceiling_is_enforced_against_the_day_not_the_process(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "0.05")
    budget.add_unlocker_request(40)        # $0.06 > ceiling
    budget.reset(persisted=False)          # restart
    with pytest.raises(budget.BudgetExceeded):
        budget.check()


def test_snapshot_separates_today_from_this_session():
    budget.add_unlocker_request(10)
    budget.reset(persisted=False)
    budget.add_unlocker_request(2)
    snap = budget.snapshot()
    assert snap["today"]["unlocker_requests"] == 12
    assert snap["session"]["unlocker_requests"] == 2
    assert snap["today"]["est_usd"] > snap["session"]["est_usd"]


def test_counts_accumulate_rather_than_overwrite():
    for _ in range(5):
        budget.add_unlocker_request(3)
    assert budget.today()["unlocker_requests"] == 15


def test_proxy_bytes_accumulate_across_zones_in_the_ledger():
    budget.add_proxy_bytes("residential", 1000)
    budget.add_proxy_bytes("datacenter", 500)
    assert budget.today()["proxy_bytes"] == 1500


def test_history_returns_dollar_estimates():
    budget.add_unlocker_request(100)
    rows = budget.history(days=7)
    assert rows and rows[0]["unlocker_requests"] == 100
    assert rows[0]["est_usd"] == pytest.approx(0.15)


def test_new_day_starts_from_zero():
    from mcp_scraper import store
    store.spend_add(unlocker_requests=1000, day="2020-01-01")
    assert budget.today()["unlocker_requests"] == 0
    assert budget.spent_usd() == 0


def test_deprecated_env_name_still_works(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "3.00")
    assert budget.max_usd() == 3.00


def test_new_env_name_wins_over_the_alias(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "3.00")
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "9.00")
    assert budget.max_usd() == 9.00


def test_new_env_zero_disables_the_deprecated_cap(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "3.00")
    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "0")
    assert budget.max_usd() is None


def test_a_broken_ledger_does_not_break_scraping(monkeypatch):
    """A failed write must not turn a successful fetch into an exception."""
    from mcp_scraper import store

    def boom(*a, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(store, "spend_add", boom)
    budget.add_unlocker_request(1)          # must not raise
    assert budget.session_usd() > 0


def test_an_unreadable_ledger_reports_zero_rather_than_crashing(monkeypatch):
    from mcp_scraper import store

    def boom(*a, **kw):
        raise RuntimeError("locked")

    monkeypatch.setattr(store, "spend_today", boom)
    assert budget.spent_usd() == 0
    budget.check()  # no ceiling configured → still fine


def test_a_cap_fails_closed_when_the_ledger_is_unreadable(monkeypatch):
    from mcp_scraper import store

    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "1")
    monkeypatch.setattr(store, "spend_today", lambda: 1 / 0)
    with pytest.raises(budget.BudgetExceeded, match="unreadable"):
        budget.check()


def test_a_cap_pauses_after_a_ledger_write_failure(monkeypatch):
    from mcp_scraper import store

    monkeypatch.setenv("BRD_MAX_USD_PER_DAY", "1")
    monkeypatch.setattr(store, "spend_add", lambda **kwargs: 1 / 0)
    budget.add_unlocker_request(1)
    with pytest.raises(budget.BudgetExceeded, match="failed to write"):
        budget.check()


def test_brd_and_proxy_client_report_the_shared_counters():
    """The old per-module counters must not have survived the move."""
    from mcp_scraper import brd, proxy_client

    budget.add_unlocker_request(3)
    budget.add_proxy_bytes("residential", 4096)
    assert brd.billable_requests() == 3
    assert proxy_client.bytes_by_zone() == {"residential": 4096}
