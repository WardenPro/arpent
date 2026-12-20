"""The leboncoin fetch chain, with every tier scripted.

No network and no BrightData: each tier is replaced by a coroutine that answers
or raises as the test says, so these tests pin the order of the tiers, what
counts as a miss, which errors surface, and which spend must never happen
twice. The proxy's HTTP client is faked too, one level down, for the retry loop.
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from arpent import brd, budget, proxy_client
from arpent.adapters import leboncoin as lbc
from arpent.adapters.leboncoin import FetchError, LeboncoinAdapter
from arpent.filters import SearchFilters

URL = "https://www.leboncoin.fr/recherche"
ADS = [{"list_id": 1}]
LISTING = object()  # the chain never looks inside a listing, so a sentinel will do

SEARCH_TIERS = {
    "unlocker": "_fetch_page_brd",  # the HTML page of the unlocker
    "proxy": "_fetch_page_proxy",
    "browser": "_fetch_page_browser",
}
DETAIL_TIERS = {
    "unlocker": "_get_detail_brd",
    "proxy": "_get_detail_proxy",
    "browser": "_get_detail_browser",
}


def _script(monkeypatch, targets):
    """Replace each tier method by a scripted one.

    `outcomes[name]` is what that tier returns, or the exception it raises. A
    tier that was not scripted answers as a miss. `calls` lists the tiers in the
    order they were asked, which is what the tests assert on."""
    calls: list[str] = []
    outcomes: dict[str, object] = {}

    def tier(name):
        async def fake(self, *args, **kwargs):
            calls.append(name)
            out = outcomes.get(name, ([], None))
            if isinstance(out, BaseException):
                raise out
            return out
        return fake

    for name, method in targets.items():
        monkeypatch.setattr(LeboncoinAdapter, method, tier(name))
    return SimpleNamespace(calls=calls, outcomes=outcomes)


@pytest.fixture
def chain(monkeypatch):
    monkeypatch.setattr(brd, "is_enabled", lambda: True)
    monkeypatch.setattr(LeboncoinAdapter, "_proxy_ready", staticmethod(lambda: True))
    return _script(monkeypatch, SEARCH_TIERS)


@pytest.fixture
def detail(monkeypatch):
    monkeypatch.setattr(brd, "is_enabled", lambda: True)
    monkeypatch.setattr(LeboncoinAdapter, "_proxy_ready", staticmethod(lambda: True))
    return _script(monkeypatch, DETAIL_TIERS)


def _fetch(backend="auto", **kw):
    served: list[str] = []
    ads, total = asyncio.run(LeboncoinAdapter()._fetch_page(URL, backend, served=served, **kw))
    return ads, total, served


def _json_route(outcome):
    """A JSON route answering `outcome`, or raising it when it is an exception.

    Returns the callable and the list of times it was asked."""
    asked: list[int] = []

    async def route():
        asked.append(1)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    return route, asked


# ----------------------------------------------------------- what is a miss


@pytest.mark.parametrize(("ads", "total", "first", "hit"), [
    ([{}], None, 0, True),    # ads answer the page
    ([{}], None, 40, True),
    ([], None, 0, False),     # no ads and no count: a block page, an interstitial
    ([], 0, 0, True),         # leboncoin's zero is a real answer, on any page
    ([], 50, 0, False),       # page 1 of a 50-ad result with no ad: a miss
    ([], 50, 40, False),      # page 2 starts at ad 40, still inside the 50
    ([], 50, 80, True),       # past the last ad: an empty answer is the truth
    ([], 120, 160, True),
])
def test_what_counts_as_a_miss(ads, total, first, hit):
    assert lbc._is_hit(ads, total, first) is hit


@pytest.mark.parametrize(("data", "expected"), [
    ({"total": 0}, 0),                              # a zero is kept, not read as unknown
    ({"a": {"total": 0}, "b": {"total": 12}}, 12),  # a stray facet cannot hide the count
    ({"a": [{"total": 7}], "b": {"total": 12}}, 7),  # first positive, depth first
    ({"total": -1}, 0),
    ({"a": {"total": 0}}, 0),
    ({"a": 1}, None),
    ({"total": "many"}, None),
])
def test_the_payload_count(data, expected):
    assert lbc._next_data_total(data) == expected


# --------------------------------------------------------- the auto chain


def test_an_unlocker_answer_ends_the_chain(chain):
    chain.outcomes["unlocker"] = (ADS, 40)
    assert _fetch() == (ADS, 40, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_a_block_page_escalates_to_the_proxy(chain):
    chain.outcomes["unlocker"] = ([], None)  # no search payload in the page
    chain.outcomes["proxy"] = (ADS, 40)
    assert _fetch() == (ADS, 40, ["proxy"])
    assert chain.calls == ["unlocker", "proxy"]


@pytest.mark.parametrize("total", [50, 120])
def test_a_first_page_announcing_ads_but_holding_none_escalates_to_the_proxy(chain, total):
    # leboncoin says there are results, and page 1 holds none: a miss.
    chain.outcomes["unlocker"] = ([], total)
    chain.outcomes["proxy"] = (ADS, 40)
    assert _fetch() == (ADS, 40, ["proxy"])
    assert chain.calls == ["unlocker", "proxy"]


def test_an_empty_page_inside_the_announced_count_escalates(chain):
    chain.outcomes["unlocker"] = ([], 120)
    chain.outcomes["proxy"] = (ADS, 40)
    assert _fetch(page=2) == (ADS, 40, ["proxy"])  # page 2 starts at ad 40, inside 120
    assert chain.calls == ["unlocker", "proxy"]


def test_an_empty_page_past_the_announced_count_is_the_answer(chain):
    chain.outcomes["unlocker"] = ([], 120)
    _, total, served = _fetch(page=4)  # page 4 starts at ad 120: nothing is left
    assert (total, served) == (120, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_a_zero_count_is_an_answer_and_is_not_paid_for_twice(chain):
    # "No match" from the unlocker: the proxy and the browser would return the
    # same nothing, so they must not be asked.
    chain.outcomes["unlocker"] = ([], 0)
    assert _fetch() == ([], 0, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_a_timeout_walks_the_whole_chain(chain):
    chain.outcomes["unlocker"] = TimeoutError("150 s")
    chain.outcomes["proxy"] = ConnectionError("proxy reset")
    chain.outcomes["browser"] = (ADS, None)
    assert _fetch() == (ADS, None, ["browser"])
    assert chain.calls == ["unlocker", "proxy", "browser"]


def test_a_spent_ceiling_stops_the_chain_instead_of_going_free(chain):
    # Once the paid ceiling is reached, auto must not fall through to the free
    # browser: the sweep stops there, as documented, and resumes tomorrow.
    chain.outcomes["unlocker"] = budget.BudgetExceeded("ceiling")
    with pytest.raises(budget.BudgetExceeded):
        _fetch()
    assert chain.calls == ["unlocker"]


def test_every_tier_raising_is_a_fetch_error(chain):
    chain.outcomes["unlocker"] = TimeoutError("150 s")
    chain.outcomes["proxy"] = ConnectionError("reset")
    chain.outcomes["browser"] = RuntimeError("no DISPLAY")
    with pytest.raises(FetchError, match="no tier answered"):
        _fetch()
    assert chain.calls == ["unlocker", "proxy", "browser"]


def test_a_miss_after_an_error_is_an_empty_miss_not_an_error(chain):
    # Something did answer (the proxy, with a block), so the caller gets an
    # empty page it can count as a gap, not an exception.
    chain.outcomes["unlocker"] = TimeoutError("150 s")
    chain.outcomes["proxy"] = ([], None)
    chain.outcomes["browser"] = RuntimeError("no DISPLAY")
    assert _fetch() == ([], None, ["miss"])


def test_the_brd_alias_is_the_unlocker_and_nothing_else(chain):
    chain.outcomes["unlocker"] = (ADS, 40)
    assert _fetch("brd") == (ADS, 40, ["unlocker"])
    assert chain.calls == ["unlocker"]


# ------------------------------------------------------- pinned backends


def test_a_pinned_unlocker_miss_does_not_escalate(chain):
    chain.outcomes["unlocker"] = ([], None)
    assert _fetch("unlocker") == ([], None, ["miss"])
    assert chain.calls == ["unlocker"]


def test_a_pinned_unlocker_error_surfaces_without_escalating(chain):
    chain.outcomes["unlocker"] = TimeoutError("150 s")
    with pytest.raises(TimeoutError):
        _fetch("unlocker")
    assert chain.calls == ["unlocker"]


def test_a_pinned_browser_is_only_the_browser(chain):
    chain.outcomes["browser"] = (ADS, None)
    assert _fetch("browser") == (ADS, None, ["browser"])
    assert chain.calls == ["browser"]


def test_a_pinned_proxy_without_credentials_is_refused(chain, monkeypatch):
    monkeypatch.setattr(LeboncoinAdapter, "_proxy_ready", staticmethod(lambda: False))
    with pytest.raises(ValueError, match="BRD_RESIDENTIAL"):
        _fetch("proxy")
    assert chain.calls == []


# ------------------------------------------------- the unlocker's JSON route


def test_a_failed_json_route_is_answered_by_the_html_page_of_the_same_unlocker(chain):
    route, asked = _json_route(TimeoutError("150 s"))
    chain.outcomes["unlocker"] = (ADS, 40)  # the HTML page answers
    assert _fetch(json_call=route) == (ADS, 40, ["unlocker"])
    assert len(asked) == 1
    assert chain.calls == ["unlocker"]  # the proxy is never asked


def test_an_empty_json_answer_is_answered_by_the_html_page_too(chain):
    route, _ = _json_route(([], None))  # a body that is not JSON
    chain.outcomes["unlocker"] = (ADS, 40)
    assert _fetch(json_call=route) == (ADS, 40, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_a_robots_refusal_is_answered_by_the_html_page(chain):
    route, _ = _json_route(brd.BRDRobotsError("disallowed by robots.txt"))
    chain.outcomes["unlocker"] = (ADS, 40)
    assert _fetch(json_call=route) == (ADS, 40, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_when_the_html_page_misses_too_the_proxy_is_asked(chain):
    route, _ = _json_route(RuntimeError("json route refused"))
    chain.outcomes["unlocker"] = ([], None)
    chain.outcomes["proxy"] = (ADS, 40)
    assert _fetch(json_call=route) == (ADS, 40, ["proxy"])
    assert chain.calls == ["unlocker", "proxy"]


def test_a_pinned_unlocker_still_answers_from_its_html_page(chain):
    route, _ = _json_route(TimeoutError("150 s"))
    chain.outcomes["unlocker"] = (ADS, 40)
    assert _fetch("unlocker", json_call=route) == (ADS, 40, ["unlocker"])
    assert chain.calls == ["unlocker"]


def test_a_pinned_unlocker_whose_html_page_fails_too_surfaces_the_error(chain):
    route, _ = _json_route(TimeoutError("150 s"))
    chain.outcomes["unlocker"] = TimeoutError("150 s on the page")
    with pytest.raises(TimeoutError):
        _fetch("unlocker", json_call=route)
    assert chain.calls == ["unlocker"]


def test_once_the_json_route_has_failed_a_search_skips_it_on_the_next_page(chain, monkeypatch):
    # Two pages of one search. The JSON route fails on page 1, so page 2 must go
    # straight to the HTML page instead of waiting for the failed route again.
    asked: list[int] = []

    async def failing_json(self, query, filters, offset):
        asked.append(offset)
        raise TimeoutError("150 s")

    monkeypatch.setattr(lbc, "_build_api_body", lambda *a, **k: {"x": 1})  # an API location
    monkeypatch.setattr(lbc, "listing_from_ad", lambda ad: None)           # fake ads, no listings
    monkeypatch.setattr(LeboncoinAdapter, "_fetch_api", failing_json)
    chain.outcomes["unlocker"] = (ADS, 40)  # the HTML pages answer
    served: list[str] = []
    asyncio.run(LeboncoinAdapter()._search_with(
        query=None, filters=SearchFilters(), start_page=1, limit=20,
        backend="auto", max_pages=2, served=served,
    ))
    assert asked == [0]  # the JSON route was asked on page 1 only
    assert served == ["unlocker", "unlocker"]
    assert chain.calls == ["unlocker", "unlocker"]  # and never the proxy


# ------------------------------------------------------- listing detail


def test_a_detail_page_without_a_listing_escalates_to_the_proxy(detail):
    detail.outcomes["unlocker"] = ValueError("could not extract listing")
    detail.outcomes["proxy"] = LISTING
    assert asyncio.run(LeboncoinAdapter().get_detail(URL)) is LISTING
    assert detail.calls == ["unlocker", "proxy"]


def test_a_detail_alias_is_pinned_to_its_backend(detail):
    detail.outcomes["unlocker"] = LISTING
    assert asyncio.run(LeboncoinAdapter().get_detail(URL, backend="brd")) is LISTING
    assert detail.calls == ["unlocker"]


def test_a_pinned_detail_unlocker_fails_without_escalating(detail):
    detail.outcomes["unlocker"] = TimeoutError("150 s")
    with pytest.raises(TimeoutError):
        asyncio.run(LeboncoinAdapter().get_detail(URL, backend="unlocker"))
    assert detail.calls == ["unlocker"]


def test_a_detail_with_every_tier_failing_says_so(detail):
    detail.outcomes.update(
        unlocker=ValueError("a"), proxy=ValueError("b"), browser=RuntimeError("c"),
    )
    with pytest.raises(FetchError):
        asyncio.run(LeboncoinAdapter().get_detail(URL))
    assert detail.calls == ["unlocker", "proxy", "browser"]


def test_a_spent_ceiling_stops_a_detail_fetch_too(detail):
    detail.outcomes["unlocker"] = budget.BudgetExceeded("ceiling")
    with pytest.raises(budget.BudgetExceeded):
        asyncio.run(LeboncoinAdapter().get_detail(URL))
    assert detail.calls == ["unlocker"]


# ------------------------------------------- the residential proxy's retries


class _Resp:
    def __init__(self, status, text=""):
        self.status_code = status
        self.text = text
        self.content = text.encode()


def _next_data_html(ads, total=40):
    blob = json.dumps({"props": {"total": total, "ads": ads}})
    return f'<html><script id="__NEXT_DATA__" type="application/json">{blob}</script></html>'


@pytest.fixture
def proxy_http(monkeypatch):
    """A fake ProxyClient that answers from a queue, one answer per try."""
    responses: list[_Resp] = []
    tried: list[str] = []

    class FakeClient:
        def __init__(self, cfg, timeout=None, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **_kw):
            tried.append(url)
            return responses.pop(0)

    monkeypatch.setattr(proxy_client, "ProxyClient", FakeClient)
    monkeypatch.setattr(proxy_client.ProxyConfig, "from_env",
                        classmethod(lambda cls, zone_kind="datacenter": "cfg"))
    monkeypatch.setattr(lbc.random, "uniform", lambda a, b: 0)  # no pause between tries
    return SimpleNamespace(responses=responses, tried=tried)


def test_the_proxy_retries_on_a_fresh_ip_until_a_page_has_data(proxy_http):
    proxy_http.responses += [_Resp(403, "blocked"), _Resp(200, _next_data_html([{"list_id": 7}]))]
    data = asyncio.run(LeboncoinAdapter()._proxy_next_data(URL))
    assert data is not None
    assert len(proxy_http.tried) == 2


def test_the_proxy_gives_up_after_its_attempts_as_a_miss(proxy_http):
    proxy_http.responses += [_Resp(403, "blocked")] * LeboncoinAdapter.PROXY_ATTEMPTS
    assert asyncio.run(LeboncoinAdapter()._fetch_page_proxy(URL)) == ([], None)
    assert len(proxy_http.tried) == LeboncoinAdapter.PROXY_ATTEMPTS


def test_the_proxy_page_keeps_a_zero_count(proxy_http):
    proxy_http.responses.append(_Resp(200, _next_data_html([], total=0)))
    assert asyncio.run(LeboncoinAdapter()._fetch_page_proxy(URL)) == ([], 0)
