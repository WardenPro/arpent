"""Session-scoped BrightData spend meter + circuit breaker.

Owns the counters for both paid transports so a single ceiling covers
them:

- **Web Unlocker** (`brd.py`) bills per successful request (~$0.0015 at
  the $1.50/CPM tier).
- **Proxy zones** (`proxy_client.py`) bill per GB of response body
  (residential ≈ $8.40/GB).

Set ``BRD_MAX_USD_PER_DAY`` to stop paid fetches once the estimate
crosses that ceiling: `check()` then raises `BudgetExceeded` *before*
the request leaves, and adapters degrade to the free local browser
instead of burning the rest of the credit. Unset or 0 = no ceiling.

Usage is accumulated in SQLite, per UTC day. It used to live in module
globals, which made the ceiling unenforceable in practice: an MCP server
is restarted on every client session, so the counter reset several times
an hour and never came close to a day's real spend.

``BRD_MAX_USD_PER_SESSION`` is still honoured as a deprecated alias, and
now means the same thing — a daily cap.
"""
from __future__ import annotations

import logging
import math
import os
from datetime import datetime, timezone
from typing import Optional

from . import brd_secrets, store

log = logging.getLogger(__name__)

# Public list prices. Overridable because BD's per-GB rate depends on the
# plan (pay-as-you-go residential is $8.40/GB, committed tiers are lower).
UNLOCKER_USD_PER_REQUEST = float(os.getenv("BRD_UNLOCKER_USD_PER_REQ", "0.0015"))
PROXY_USD_PER_GB = float(os.getenv("BRD_PROXY_USD_PER_GB", "8.40"))
# A residential page (410 KB at $8.40/GB, see leboncoin._fetch_page), doubled for
# the refused exits before it. An estimate: this route is billed by weight.
_PROXY_PAGE_USD = 0.0066

_BYTES_PER_GB = 1_073_741_824

# Process-local view, reported alongside the persisted daily total so a
# caller can tell "this session" from "today".
_unlocker_requests = 0
_proxy_bytes: dict[str, int] = {}
# Set once per process so a long agent loop doesn't log the same warning
# on every blocked request.
_warned = False
_ledger_write_failed = False


class BudgetExceeded(RuntimeError):
    """The session spend ceiling is reached; this call was not sent.

    Not a transport failure — retrying the same or another *paid* backend
    raises again. Callers should fall back to a free backend (local
    browser) or surface the ceiling to the user.
    """


def utc_day(at: float) -> str:
    return datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y-%m-%d")


def page_usd(backend: str) -> float:
    """The most one page asked of this paid backend should cost."""
    return UNLOCKER_USD_PER_REQUEST if backend == "unlocker" else _PROXY_PAGE_USD


def max_usd() -> Optional[float]:
    """Daily ceiling in USD, or None when unlimited."""
    for var in ("BRD_MAX_USD_PER_DAY", "BRD_MAX_USD_PER_SESSION"):
        raw = (brd_secrets.get(var) or "").strip()
        if not raw:
            continue
        try:
            value = float(raw)
        except ValueError:
            raise BudgetExceeded(f"{var} must be a finite non-negative number") from None
        if not math.isfinite(value) or value < 0:
            raise BudgetExceeded(f"{var} must be a finite non-negative number")
        # A configured zero explicitly disables the cap and must override the
        # deprecated variable, just like any positive new-style value does.
        return value or None
    return None


def unlocker_requests() -> int:
    """Billable Web Unlocker requests since process start."""
    return _unlocker_requests


def proxy_bytes_by_zone() -> dict[str, int]:
    """Response bytes pulled through each proxy zone since process start."""
    return dict(_proxy_bytes)


def _usd(unlocker_requests_: int, proxy_bytes: int) -> float:
    return (unlocker_requests_ * UNLOCKER_USD_PER_REQUEST
            + proxy_bytes / _BYTES_PER_GB * PROXY_USD_PER_GB)


def session_usd() -> float:
    """Estimated spend by THIS process since it started."""
    return _usd(_unlocker_requests, sum(_proxy_bytes.values()))


def today() -> dict:
    """Persisted usage for the current UTC day. Zeros if the DB is unreadable."""
    try:
        return store.spend_today()
    except Exception as e:
        log.warning("spend ledger unreadable (%s: %s) — treating today as empty",
                    type(e).__name__, e)
        return {"day": "?", "unlocker_requests": 0, "proxy_bytes": 0}


def spent_usd() -> float:
    """Estimated spend TODAY, across every process. This is what `check()`
    compares against — BrightData's dashboard stays authoritative."""
    t = today()
    return _usd(t["unlocker_requests"], t["proxy_bytes"])


def _persist(*, unlocker_requests_: int = 0, proxy_bytes: int = 0) -> None:
    """Accumulate onto today's ledger row.

    A failed write cannot undo the completed fetch, so record the failure and
    pause subsequent paid requests when a cap is configured.
    """
    global _ledger_write_failed
    try:
        store.spend_add(unlocker_requests=unlocker_requests_, proxy_bytes=proxy_bytes)
    except Exception as e:
        _ledger_write_failed = True
        log.warning("could not record BrightData usage (%s: %s)", type(e).__name__, e)


def add_unlocker_request(n: int = 1) -> None:
    global _unlocker_requests
    _unlocker_requests += n
    _persist(unlocker_requests_=n)


def add_proxy_bytes(zone: str, n: int) -> None:
    if n > 0:
        _proxy_bytes[zone] = _proxy_bytes.get(zone, 0) + n
        _persist(proxy_bytes=n)


def check() -> None:
    """Raise `BudgetExceeded` when the ceiling is reached.

    Call this immediately before a billable request. Concurrent requests
    can still overshoot by the cost of all requests already in flight; strict
    reservation requires a separate atomic ledger operation.
    """
    global _warned
    ceiling = max_usd()
    if ceiling is None:
        return
    if _ledger_write_failed:
        raise BudgetExceeded("BrightData spend ledger failed to write; paid requests are paused")
    try:
        t = store.spend_today()
    except Exception as exc:
        raise BudgetExceeded("BrightData spend ledger is unreadable; paid requests are paused") from exc
    spent = _usd(t["unlocker_requests"], t["proxy_bytes"])
    if spent < ceiling:
        return
    if not _warned:
        _warned = True
        log.warning(
            "BrightData daily budget exhausted: ~$%.4f spent of $%.2f on %s "
            "(BRD_MAX_USD_PER_DAY). Paid backends are refused until the ceiling "
            "is raised or the day rolls over.",
            spent, ceiling, t["day"],
        )
    raise BudgetExceeded(
        f"daily budget exhausted: ~${spent:.4f} spent of ${ceiling:.2f} on "
        f"{t['day']} (BRD_MAX_USD_PER_DAY). {t['unlocker_requests']} unlocker "
        f"request(s), {t['proxy_bytes'] / _BYTES_PER_GB:.4f} GB of proxy traffic. "
        f"Use backend='browser' to keep going for free."
    )


def snapshot() -> dict:
    """Spend summary for the `scrape_backends` MCP tool.

    `today` is what the ceiling is enforced against; `session` is what this
    process alone did, which is the number a caller usually wants after a
    single bulk run.
    """
    try:
        ceiling = max_usd()
        config_error = None
    except BudgetExceeded as exc:
        ceiling = None
        config_error = str(exc)
    t = today()
    spent = _usd(t["unlocker_requests"], t["proxy_bytes"])
    session_bytes = sum(_proxy_bytes.values())
    return {
        "today": {
            "day": t["day"],
            "unlocker_requests": t["unlocker_requests"],
            "proxy_gb": round(t["proxy_bytes"] / _BYTES_PER_GB, 4),
            "est_usd": round(spent, 4),
        },
        "session": {
            "scope": "this server process, since start",
            "unlocker_requests": _unlocker_requests,
            "proxy_bytes_by_zone": dict(_proxy_bytes),
            "proxy_gb": round(session_bytes / _BYTES_PER_GB, 4),
            "est_usd": round(session_usd(), 4),
        },
        "max_usd_per_day": ceiling,
        "config_error": config_error,
        "remaining_usd": round(ceiling - spent, 4) if ceiling is not None else None,
        "exceeded": config_error is not None or (ceiling is not None and spent >= ceiling),
        # Kept so existing callers/tests reading the flat keys keep working.
        "unlocker_billable_requests": _unlocker_requests,
        "proxy_bytes_by_zone": dict(_proxy_bytes),
        "total_est_usd": round(spent, 4),
    }


def history(days: int = 14) -> list[dict]:
    """Per-day usage with the dollar estimate attached, most recent first."""
    try:
        rows = store.spend_history(days=days)
    except Exception as e:
        log.warning("spend history unreadable (%s: %s)", type(e).__name__, e)
        return []
    return [
        {**r,
         "proxy_gb": round(r["proxy_bytes"] / _BYTES_PER_GB, 4),
         "est_usd": round(_usd(r["unlocker_requests"], r["proxy_bytes"]), 4)}
        for r in rows
    ]


def reset(*, persisted: bool = True) -> None:
    """Zero the counters. For tests; the server never calls this."""
    global _unlocker_requests, _warned, _ledger_write_failed
    _unlocker_requests = 0
    _proxy_bytes.clear()
    _warned = False
    _ledger_write_failed = False
    if persisted:
        try:
            store.spend_clear()
        except Exception:
            pass
