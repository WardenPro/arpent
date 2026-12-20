"""Generic rotating-proxy HTTP client (BrightData-compatible).

Used as the *cheap* alternative to Web Unlocker for high-volume work:
- Web Unlocker (current `brd.py`): $1.50/CPM, server-side captcha solver,
  pays for failure-free fetches → great for low-volume LLM-driven calls.
- Proxy zones (this file): $/GB billing, raw rotating IP, we own the
  cookie/header strategy → 5-10× cheaper for bulk JSON API work.

Zone types supported transparently (zone name is set per-call):
- `datacenter`     — cheapest, IPs flagged by DataDome → use for warmup/test
- `datacenter_shared` — shared IPs, sometimes flagged
- `residential`    — clean IPs, $8-12/GB, needed for protected endpoints
- `mobile`         — most premium, $30+/GB, fallback when residential blocked

Sticky sessions (`session-<id>` token) reuse the same exit IP so cookies
issued by DataDome on request 1 stay valid for the next ~30 minutes of
requests. Burn the session and pick a new one on first 403/429.

The transport is `curl_cffi`, not httpx: DataDome fingerprints the TLS
handshake (JA3) and httpx's does not look like Chrome's, whatever the
headers say. Measured on leboncoin search pages through the same
residential zone, alternating pages, 4 s apart: httpx 2/10 usable
responses, curl_cffi with `impersonate` 7/10. Same bytes, same price —
3.5× fewer 403s and fewer retries.
"""
from __future__ import annotations

import logging
import os
import secrets
import string
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

from curl_cffi import requests as curl_requests

from . import brd_secrets, budget

log = logging.getLogger(__name__)

# BrightData "Super Proxy" endpoint. All zones go through the same host:port
# — the zone is selected via the username token, not a per-zone URL.
DEFAULT_HOST = os.getenv("BRD_PROXY_HOST", "brd.superproxy.io")
DEFAULT_PORT = int(os.getenv("BRD_PROXY_PORT", "44445"))  # HTTPS-aware

# Which browser's TLS + HTTP/2 fingerprint to present. Keep it a version
# curl_cffi actually ships a profile for (`chrome`, `chrome131`, `chrome136`,
# …); an unknown name raises at request time. Callers that set their own
# User-Agent should match this one — a Chrome 131 handshake carrying a
# Chrome 99 UA is a stronger bot signal than either alone.
IMPERSONATE = os.getenv("BRD_IMPERSONATE", "chrome131")


def _rand_session(n: int = 10) -> str:
    return "".join(secrets.choice(string.ascii_lowercase + string.digits) for _ in range(n))


# Proxy zones bill per GB (residential ≈ $8.40/GB), so bytes are the unit
# that matters here — not request count. `budget` owns the counter so the
# session ceiling covers proxy and Web Unlocker together.
def bytes_by_zone() -> dict[str, int]:
    """Response bytes pulled through each proxy zone since process start."""
    return budget.proxy_bytes_by_zone()


@dataclass
class ProxyConfig:
    customer: str           # e.g. "hl_0123abcd"   (BD customer id)
    zone: str               # e.g. "datacenter"    (BD zone name)
    password: str           # zone-specific password (NOT the api token)
    country: str = "fr"
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT

    @classmethod
    def from_env(cls, zone_kind: str = "datacenter") -> ProxyConfig:
        """Load config for a zone kind.

        Env vars looked up (first match wins per field):
          - BRD_CUSTOMER                                 (shared across zones)
          - BRD_<KIND>_ZONE      / BRD_PROXY_ZONE         (zone name)
          - BRD_<KIND>_PASSWORD  / BRD_PROXY_PASSWORD     (zone password)
          - BRD_<KIND>_COUNTRY   / BRD_PROXY_COUNTRY      (default fr)

        `zone_kind` is uppercased for env var lookup
        (datacenter → BRD_DATACENTER_ZONE).
        """
        K = zone_kind.upper()
        customer = brd_secrets.get("BRD_CUSTOMER")
        if not customer:
            raise RuntimeError(
                "BRD_CUSTOMER not set. Add to .env (BrightData → Settings → "
                "Customer ID, format hl_xxxxxxxx)."
            )
        zone = brd_secrets.get(f"BRD_{K}_ZONE") or os.getenv("BRD_PROXY_ZONE")
        if not zone:
            raise RuntimeError(
                f"BRD_{K}_ZONE not set. Create a `{zone_kind}` zone in "
                "BrightData dashboard, then add BRD_{K}_ZONE=<zone_name>."
            )
        password = (
            brd_secrets.get(f"BRD_{K}_PASSWORD")
            or os.getenv("BRD_PROXY_PASSWORD")
        )
        if not password:
            raise RuntimeError(
                f"BRD_{K}_PASSWORD not set. Get the zone password from "
                f"BrightData zone `{zone}` → Access parameters → Password."
            )
        return cls(
            customer=customer,
            zone=zone,
            password=password,
            country=brd_secrets.get(f"BRD_{K}_COUNTRY") or os.environ.get("BRD_PROXY_COUNTRY", "fr"),
        )


def proxy_url(cfg: ProxyConfig, session: Optional[str] = None) -> str:
    """Build the proxy URL with optional sticky-session token.

    Format: http://brd-customer-<id>-zone-<zone>-country-<cc>[-session-<sid>]:<pw>@host:port
    Sticky session keeps the same exit IP across requests (DD cookie reuse).
    """
    parts = [
        f"brd-customer-{cfg.customer}",
        f"zone-{cfg.zone}",
        f"country-{cfg.country}",
    ]
    if session:
        parts.append(f"session-{session}")
    user = "-".join(parts)
    return f"http://{quote(user, safe='')}:{quote(cfg.password, safe='')}@{cfg.host}:{cfg.port}"


class ProxyClient:
    """Async HTTP client that routes every request through a BD proxy.

    One client = one sticky session by default. Burn the session and
    re-instantiate when you hit a captcha (403/anti-bot).
    """

    def __init__(
        self,
        cfg: ProxyConfig,
        session: Optional[str] = None,
        timeout: float = 30.0,
        verify: Optional[bool | str] = None,
        impersonate: str = IMPERSONATE,
    ):
        self.cfg = cfg
        self.session = session or _rand_session()
        self._timeout = timeout
        # HTTPS interception needs the proxy's CA certificate. A caller may
        # deliberately opt out, but silent global verification bypass is unsafe.
        self._verify: bool | str = (
            verify if verify is not None else
            os.getenv("BRD_PROXY_CA_BUNDLE") or
            os.getenv("BRD_PROXY_INSECURE", "").lower() not in {"1", "true", "yes"}
        )
        self._impersonate = impersonate
        self._client: curl_requests.AsyncSession[curl_requests.Response] | None = None

    async def __aenter__(self) -> ProxyClient:
        url = proxy_url(self.cfg, self.session)
        try:
            self._client = curl_requests.AsyncSession(
                proxies={"http": url, "https": url},
                timeout=self._timeout,
                # curl_cffi reads a str as a CA bundle path (CAINFO and
                # PROXY_CAINFO) but annotates the argument as bool only.
                verify=self._verify,  # type: ignore[arg-type]
                impersonate=self._impersonate,
                allow_redirects=True,
            )
        except Exception as error:
            raise self._safe_transport_error(error) from None
        return self

    async def __aexit__(self, *exc) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    @property
    def client(self) -> curl_requests.AsyncSession[curl_requests.Response]:
        if self._client is None:
            raise RuntimeError("ProxyClient must be used inside `async with`")
        return self._client

    def _meter(self, r):
        # Bill on WIRE bytes, not decompressed ones. Every scrape accepts
        # gzip/br and leboncoin's SSR HTML compresses ~4.5x (measured: 434 KB
        # on the wire, 1.95 MB decoded), so len(r.content) would over-state
        # the invoice by that factor — enough to trip the daily ceiling long
        # before the money is actually spent. curl reports the transferred
        # counts itself; `response_size` is body + response headers, which is
        # what BrightData meters. Fall back to the decoded length only if the
        # transport did not track it.
        wire = getattr(r, "response_size", 0) or len(r.content)
        budget.add_proxy_bytes(self.cfg.zone, wire)
        return r

    def _safe_transport_error(self, error: Exception) -> RuntimeError:
        # curl errors may print the proxy URL, including its password. This
        # exception can reach an MCP tool response, so scrub both URL-encoded
        # and plain forms before returning it to the caller.
        message = str(error)
        for secret in (self.cfg.password, quote(self.cfg.password, safe="")):
            if secret:
                message = message.replace(secret, "[redacted]")
        return RuntimeError(f"proxy transport failed ({type(error).__name__}): {message[:500]}")

    async def get(self, url: str, **kw):
        budget.check()
        try:
            return self._meter(await self.client.get(url, **kw))
        except Exception as error:
            raise self._safe_transport_error(error) from None

    async def post(self, url: str, **kw):
        budget.check()
        try:
            return self._meter(await self.client.post(url, **kw))
        except Exception as error:
            raise self._safe_transport_error(error) from None


async def probe(cfg: ProxyConfig, session: Optional[str] = None) -> dict:
    """Send one request to BD's official egress-info endpoint.

    Uses `geo.brdtest.com/mygeo.json` (always whitelisted on any BD zone)
    instead of lumtest.com — the latter is treated as a third-party host
    and rejected by zones with a target whitelist enabled.

    Returns: {ok, exit_ip, country, asn, asn_org, latency_ms, session_id, zone}
    or {ok: False, error, session_id, zone} on failure.
    """
    t0 = time.monotonic()
    async with ProxyClient(cfg, session=session, timeout=15.0) as cli:
        try:
            # BD's own diagnostic endpoint — exempt from zone whitelist.
            r = await cli.get("https://geo.brdtest.com/mygeo.json")
            elapsed = round((time.monotonic() - t0) * 1000)
            r.raise_for_status()
            data = r.json()
            return {
                "ok": True,
                "exit_ip": data.get("ip"),
                "country": (data.get("country") or "").upper(),
                "city": data.get("city"),
                "asn": (data.get("asn") or {}).get("asnum"),
                "asn_org": (data.get("asn") or {}).get("org_name"),
                "latency_ms": elapsed,
                "session_id": cli.session,
                "zone": cfg.zone,
            }
        except Exception as e:
            return {
                "ok": False,
                "error": f"{type(e).__name__}: {e}",
                "latency_ms": round((time.monotonic() - t0) * 1000),
                "session_id": cli.session,
                "zone": cfg.zone,
            }
