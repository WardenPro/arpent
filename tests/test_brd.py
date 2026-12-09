"""Offline tests for the Web Unlocker client: error classification,
retry policy, billing counter and the budget circuit breaker.

These cover the money path — a misclassified error either burns retries
on something that will never succeed, or gives up on something that
would have worked on the next attempt.
"""
from __future__ import annotations

import httpx
import pytest

from mcp_scraper import brd, budget

GOOD_HTML = "<html>" + "x" * 6000 + "</html>"


@pytest.fixture(autouse=True)
def brd_env(monkeypatch):
    monkeypatch.setenv("BRD_TOKEN", "test-token")
    monkeypatch.setenv("BRD_ZONE", "testzone")
    monkeypatch.delenv("BRD_MAX_USD_PER_SESSION", raising=False)
    budget.reset()
    yield
    budget.reset()


def client_for(responses) -> httpx.AsyncClient:
    """AsyncClient replaying `responses` (callables or httpx.Response) in order."""
    seq = list(responses)
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        r = seq[min(calls["n"], len(seq) - 1)]
        calls["n"] += 1
        return r(request) if callable(r) else r

    cx = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    cx.calls = calls  # type: ignore[attr-defined]
    return cx


# ---------- looks_blocked ----------

def test_short_body_is_treated_as_blocked():
    assert brd.looks_blocked("<html>too small</html>")


def test_captcha_marker_is_blocked_despite_size():
    assert brd.looks_blocked("<html>" + "x" * 6000 + "captcha-delivery.com</html>")


def test_real_page_is_not_blocked():
    assert not brd.looks_blocked(GOOD_HTML)


# ---------- fetch_html error classification ----------

async def test_robots_header_raises_immediately_on_get():
    """GET is deterministic per path — retrying the same robots refusal
    just burns wall-clock."""
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "ub_bad_endpoint_robots"})])
    with pytest.raises(brd.BRDRobotsError, match="robots"):
        await brd.fetch_html("https://x/finder", client=cx, retries=5)
    assert cx.calls["n"] == 1


async def test_captcha_failure_is_not_retried():
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "resolve_failed_geetest"})])
    with pytest.raises(brd.BRDCaptchaError):
        await brd.fetch_html("https://x", client=cx, retries=5)
    assert cx.calls["n"] == 1


async def test_zone_config_error_is_not_retried():
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "client_quota_exceeded"})])
    with pytest.raises(brd.BRDConfigError):
        await brd.fetch_html("https://x", client=cx, retries=5)
    assert cx.calls["n"] == 1


async def test_transient_error_code_is_retried_then_succeeds():
    cx = client_for([
        httpx.Response(200, headers={"x-brd-error-code": "upstream_5xx"}),
        httpx.Response(200, text=GOOD_HTML),
    ])
    assert await brd.fetch_html("https://x", client=cx, retries=2) == GOOD_HTML
    assert cx.calls["n"] == 2


async def test_blocked_body_is_retried():
    cx = client_for([
        httpx.Response(200, text="<html>captcha-delivery.com" + "x" * 6000 + "</html>"),
        httpx.Response(200, text=GOOD_HTML),
    ])
    assert await brd.fetch_html("https://x", client=cx, retries=2) == GOOD_HTML


async def test_4xx_is_terminal():
    cx = client_for([httpx.Response(404, text="not found")])
    with pytest.raises(brd.BRDError, match="404"):
        await brd.fetch_html("https://x", client=cx, retries=3)
    assert cx.calls["n"] == 1


async def test_exhausted_retries_raise_with_the_last_error():
    cx = client_for([httpx.Response(503, text="down")])
    with pytest.raises(brd.BRDError, match="exhausted"):
        await brd.fetch_html("https://x", client=cx, retries=1)
    assert cx.calls["n"] == 2  # retries=1 → 2 attempts


# ---------- billing ----------

async def test_only_successful_fetches_are_billed():
    cx = client_for([
        httpx.Response(200, headers={"x-brd-error-code": "upstream_5xx"}),
        httpx.Response(200, text=GOOD_HTML),
    ])
    await brd.fetch_html("https://x", client=cx, retries=2)
    assert brd.billable_requests() == 1


async def test_failed_fetch_is_not_billed():
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "client_auth"})])
    with pytest.raises(brd.BRDConfigError):
        await brd.fetch_html("https://x", client=cx)
    assert brd.billable_requests() == 0


# ---------- POST / robots retry policy ----------

def robots_body_response(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="Request Failed: not available for immediate download")


async def test_post_retries_the_intermittent_robots_refusal():
    """leboncoin's /finder/ is robots-disallowed but lands ~50% of the time;
    giving up on the first refusal would force the 5x heavier HTML path."""
    cx = client_for([robots_body_response, robots_body_response,
                     httpx.Response(200, text='{"ads":[]}')])
    out = await brd.fetch_post_json("https://api/finder", "{}", {}, client=cx, retries=8)
    assert out == '{"ads":[]}'
    assert cx.calls["n"] == 3


async def test_post_robots_header_is_also_retried():
    cx = client_for([
        httpx.Response(200, headers={"x-brd-error-code": "ub_bad_endpoint_robots"}),
        httpx.Response(200, text='{"ads":[]}'),
    ])
    assert await brd.fetch_post_json("https://api/f", "{}", {}, client=cx, retries=8)
    assert cx.calls["n"] == 2


async def test_post_surfaces_robots_error_after_the_budget_is_spent():
    """The message must name the fix, not just say 'exhausted retries'."""
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "ub_bad_endpoint_robots"})])
    with pytest.raises(brd.BRDRobotsError, match="robots.txt compliance"):
        await brd.fetch_post_json("https://api/f", "{}", {}, client=cx, retries=3)
    assert cx.calls["n"] == 3


async def test_post_config_error_is_not_retried():
    cx = client_for([httpx.Response(200, headers={"x-brd-error-code": "client_forbidden"})])
    with pytest.raises(brd.BRDConfigError):
        await brd.fetch_post_json("https://api/f", "{}", {}, client=cx, retries=8)
    assert cx.calls["n"] == 1


async def test_post_success_is_billed_once():
    cx = client_for([robots_body_response, httpx.Response(200, text="{}")])
    await brd.fetch_post_json("https://api/f", "{}", {}, client=cx, retries=8)
    assert brd.billable_requests() == 1


# ---------- budget circuit breaker ----------

async def test_budget_blocks_get_before_any_request_leaves(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "0.001")
    budget.add_unlocker_request(1)
    cx = client_for([httpx.Response(200, text=GOOD_HTML)])
    with pytest.raises(budget.BudgetExceeded):
        await brd.fetch_html("https://x", client=cx)
    assert cx.calls["n"] == 0, "budget was checked after paying"


async def test_budget_blocks_post_before_any_request_leaves(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "0.001")
    budget.add_unlocker_request(1)
    cx = client_for([httpx.Response(200, text="{}")])
    with pytest.raises(budget.BudgetExceeded):
        await brd.fetch_post_json("https://api/f", "{}", {}, client=cx)
    assert cx.calls["n"] == 0


async def test_budget_allows_fetches_below_the_ceiling(monkeypatch):
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "1.00")
    cx = client_for([httpx.Response(200, text=GOOD_HTML)])
    assert await brd.fetch_html("https://x", client=cx) == GOOD_HTML


# ---------- config ----------

def test_is_enabled_follows_the_token(monkeypatch):
    assert brd.is_enabled()
    monkeypatch.delenv("BRD_TOKEN")
    assert not brd.is_enabled()


async def test_missing_token_raises_before_sending(monkeypatch):
    monkeypatch.delenv("BRD_TOKEN")
    cx = client_for([httpx.Response(200, text=GOOD_HTML)])
    with pytest.raises(brd.BRDError, match="BRD_TOKEN"):
        await brd.fetch_html("https://x", client=cx)
    assert cx.calls["n"] == 0


async def test_zone_and_country_are_sent_in_the_payload(monkeypatch):
    monkeypatch.setenv("BRD_ZONE", "myzone")
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        seen.update(json.loads(request.content))
        return httpx.Response(200, text=GOOD_HTML)

    cx = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await brd.fetch_html("https://target/page", client=cx, country="fr")
    assert seen["zone"] == "myzone"
    assert seen["country"] == "fr"
    assert seen["url"] == "https://target/page"
    assert seen["format"] == "raw"


async def test_post_sends_method_body_and_target_headers():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        seen.update(json.loads(request.content))
        return httpx.Response(200, text="{}")

    cx = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await brd.fetch_post_json(
        "https://api/f", '{"q":1}', {"X-Test": "1"}, client=cx,
    )
    assert seen["method"] == "POST"
    assert seen["body"] == '{"q":1}'
    assert seen["headers"] == {"X-Test": "1"}
