"""Offline tests for the rotating-proxy client: URL/session shape,
env-var resolution, byte metering and the budget breaker.

The proxy zone bills per GB, so the metering here is what turns "$0.11
disappeared" into a number the `scrape_backends` tool can show.
"""
from __future__ import annotations

import pytest

from arpent import budget, proxy_client
from arpent.proxy_client import ProxyClient, ProxyConfig, proxy_url


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for var in (
        "BRD_CUSTOMER", "BRD_PROXY_ZONE", "BRD_PROXY_PASSWORD", "BRD_PROXY_COUNTRY",
        "BRD_RESIDENTIAL_ZONE", "BRD_RESIDENTIAL_PASSWORD", "BRD_RESIDENTIAL_COUNTRY",
        "BRD_DATACENTER_ZONE", "BRD_DATACENTER_PASSWORD",
        "BRD_MAX_USD_PER_SESSION",
    ):
        monkeypatch.delenv(var, raising=False)
    budget.reset()
    yield
    budget.reset()


CFG = ProxyConfig(customer="hl_abc", zone="resi", password="pw", country="fr")


# ---------- URL shape ----------

def test_proxy_url_without_session():
    url = proxy_url(CFG)
    assert url.startswith("http://brd-customer-hl_abc-zone-resi-country-fr:pw@")
    assert "session-" not in url


def test_proxy_url_with_sticky_session():
    assert "-session-abc123:pw@" in proxy_url(CFG, session="abc123")


def test_proxy_url_carries_host_and_port():
    cfg = ProxyConfig(customer="c", zone="z", password="p", host="h.example", port=1234)
    assert proxy_url(cfg).endswith("@h.example:1234")


def test_proxy_url_quotes_credentials():
    cfg = ProxyConfig(customer="c", zone="z", password="p@ss:word")
    assert "p%40ss%3Aword@" in proxy_url(cfg)


# ---------- env resolution ----------

def test_from_env_uses_the_kind_specific_vars(monkeypatch):
    monkeypatch.setenv("BRD_CUSTOMER", "hl_1")
    monkeypatch.setenv("BRD_RESIDENTIAL_ZONE", "resi_zone")
    monkeypatch.setenv("BRD_RESIDENTIAL_PASSWORD", "resi_pw")
    cfg = ProxyConfig.from_env("residential")
    assert (cfg.zone, cfg.password, cfg.country) == ("resi_zone", "resi_pw", "fr")


def test_from_env_falls_back_to_the_generic_vars(monkeypatch):
    monkeypatch.setenv("BRD_CUSTOMER", "hl_1")
    monkeypatch.setenv("BRD_PROXY_ZONE", "generic")
    monkeypatch.setenv("BRD_PROXY_PASSWORD", "generic_pw")
    assert ProxyConfig.from_env("datacenter").zone == "generic"


def test_from_env_country_override(monkeypatch):
    monkeypatch.setenv("BRD_CUSTOMER", "hl_1")
    monkeypatch.setenv("BRD_PROXY_ZONE", "z")
    monkeypatch.setenv("BRD_PROXY_PASSWORD", "p")
    monkeypatch.setenv("BRD_PROXY_COUNTRY", "de")
    assert ProxyConfig.from_env("datacenter").country == "de"


@pytest.mark.parametrize(
    "present,missing_marker",
    [
        ({}, "BRD_CUSTOMER"),
        ({"BRD_CUSTOMER": "hl_1"}, "ZONE"),
        ({"BRD_CUSTOMER": "hl_1", "BRD_PROXY_ZONE": "z"}, "PASSWORD"),
    ],
)
def test_from_env_error_names_the_missing_var(monkeypatch, present, missing_marker):
    for k, v in present.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(RuntimeError, match=missing_marker):
        ProxyConfig.from_env("datacenter")


# ---------- lifecycle ----------

async def test_client_outside_context_manager_raises():
    with pytest.raises(RuntimeError, match="async with"):
        _ = ProxyClient(CFG).client


def test_session_is_generated_when_not_given():
    a, b = ProxyClient(CFG).session, ProxyClient(CFG).session
    assert a and b and a != b


# ---------- metering + budget ----------

class FakeResponse:
    """What curl_cffi hands back: decoded body plus its own wire counters."""

    def __init__(self, content: bytes, response_size: int | None = None):
        self.content = content
        self.response_size = len(content) if response_size is None else response_size
        self.status_code = 200
        self.headers: dict[str, str] = {}


class FakeSession:
    def __init__(self, response: FakeResponse, calls: dict, kwargs: dict):
        self._response = response
        self._calls = calls
        kwargs.update(self._init_kwargs)

    async def get(self, url, **kw):
        self._calls["n"] = self._calls.get("n", 0) + 1
        return self._response

    async def post(self, url, **kw):
        return await self.get(url, **kw)

    async def close(self):
        pass


def stub(monkeypatch, response: FakeResponse, calls: dict) -> dict:
    """Replace curl_cffi's AsyncSession. Returns the kwargs it was built with,
    so a test can assert on the impersonation profile without a network call."""
    seen: dict = {}

    def build(**kw):
        seen.update(kw)
        s = FakeSession.__new__(FakeSession)
        s._response, s._calls = response, calls
        return s

    monkeypatch.setattr(proxy_client.curl_requests, "AsyncSession", build)
    return seen


async def test_the_session_impersonates_a_browser(monkeypatch):
    """The whole reason this client is not httpx: DataDome reads the TLS
    handshake. Measured 7/10 usable leboncoin pages with impersonation vs
    2/10 without, through the same residential zone."""
    # A real .env may already have loaded a CA bundle into os.environ.
    monkeypatch.delenv("BRD_PROXY_CA_BUNDLE", raising=False)
    monkeypatch.delenv("BRD_PROXY_INSECURE", raising=False)
    seen = stub(monkeypatch, FakeResponse(b"x"), {})
    async with ProxyClient(CFG) as cli:
        await cli.get("https://target/a")
    assert seen["impersonate"].startswith("chrome")
    assert seen["proxies"]["https"] == proxy_url(CFG, cli.session)
    assert seen["verify"] is True


@pytest.mark.parametrize("kwargs,timeout", [({}, 30.0), ({"timeout": 7.5}, 7.5)])
async def test_the_session_is_built_with_the_client_timeout(monkeypatch, kwargs, timeout):
    """The caller's timeout reaches curl, rather than curl_cffi's own default."""
    seen = stub(monkeypatch, FakeResponse(b"x"), {})
    async with ProxyClient(CFG, **kwargs):
        pass
    assert seen["timeout"] == timeout


async def test_transport_error_does_not_expose_proxy_password(monkeypatch):
    cfg = ProxyConfig(customer="c", zone="z", password="p@ss:word")

    class BrokenSession:
        async def get(self, url, **kwargs):
            raise RuntimeError("proxy at http://user:p%40ss%3Aword@host failed")

        async def close(self):
            pass

    monkeypatch.setattr(proxy_client.curl_requests, "AsyncSession", lambda **kw: BrokenSession())
    async with ProxyClient(cfg) as cli:
        with pytest.raises(RuntimeError, match="redacted") as exc:
            await cli.get("https://www.leboncoin.fr/")
    assert cfg.password not in str(exc.value)
    assert "p%40ss%3Aword" not in str(exc.value)


async def test_custom_ca_path_reaches_the_real_session_without_a_request(monkeypatch, tmp_path):
    bundle = str(tmp_path / "custom-ca.pem")
    monkeypatch.setenv("BRD_PROXY_CA_BUNDLE", bundle)
    async with ProxyClient(CFG) as proxy:
        assert proxy.client.verify == bundle


async def test_response_bytes_are_metered_per_zone(monkeypatch):
    body = b"x" * 4096
    stub(monkeypatch, FakeResponse(body), {})
    async with ProxyClient(CFG) as cli:
        await cli.get("https://target/a")
        await cli.get("https://target/b")
    assert budget.proxy_bytes_by_zone() == {"resi": 2 * len(body)}


def test_meter_prefers_the_transferred_byte_count():
    """BrightData bills bytes on the wire. Every scrape accepts gzip/br and
    leboncoin's SSR HTML compresses ~4.5x (measured: 434 KB transferred,
    1.95 MB decoded), so charging len(content) would trip the daily ceiling
    well before the money is actually spent. curl reports both; `_meter` must
    take the transferred one."""
    ProxyClient(CFG)._meter(FakeResponse(b"x" * 4_346, response_size=1_603))
    assert budget.proxy_bytes_by_zone()["resi"] == 1_603


def test_meter_falls_back_when_the_transport_did_not_count():
    ProxyClient(CFG)._meter(FakeResponse(b"x" * 500, response_size=0))
    assert budget.proxy_bytes_by_zone()["resi"] == 500


async def test_post_is_metered_too(monkeypatch):
    stub(monkeypatch, FakeResponse(b"y" * 100), {})
    async with ProxyClient(CFG) as cli:
        await cli.post("https://target/a", json={"q": 1})
    assert budget.proxy_bytes_by_zone()["resi"] == 100


async def test_metered_bytes_feed_the_spend_estimate(monkeypatch):
    stub(monkeypatch, FakeResponse(b"z" * (1024 * 1024)), {})   # 1 MiB
    async with ProxyClient(CFG) as cli:
        await cli.get("https://target/a")
    expected = budget.PROXY_USD_PER_GB / 1024
    assert budget.spent_usd() == pytest.approx(expected, rel=1e-6)


@pytest.mark.parametrize("verb", ["get", "post"])
async def test_budget_blocks_the_request_before_sending(monkeypatch, verb):
    # BRD_MAX_USD_PER_DAY wins over the deprecated alias in `budget.max_usd`,
    # and importing the server anywhere in the suite loads .env — where a real
    # daily ceiling lives. Without clearing it, this test silently measures the
    # user's cap instead of the 0.001 it means to set, and passes only while
    # the day's spend happens to be zero.
    monkeypatch.delenv("BRD_MAX_USD_PER_DAY", raising=False)
    monkeypatch.setenv("BRD_MAX_USD_PER_SESSION", "0.001")
    budget.add_unlocker_request(1)
    calls: dict = {}
    stub(monkeypatch, FakeResponse(b"x"), calls)
    async with ProxyClient(CFG) as cli:
        with pytest.raises(budget.BudgetExceeded):
            await getattr(cli, verb)("https://target/a")
    assert calls.get("n", 0) == 0
