"""BrightData Web Unlocker API client.

Drop-in HTTP replacement for patchright on protected targets:
- DataDome / Cloudflare / PerimeterX bypass handled server-side
- Residential IP rotation in the requested country
- Pay-for-success ($1.50/CPM) — failed requests are not billed

Activated when ``BRD_TOKEN`` is set in the environment. Otherwise the
calling adapter is expected to fall back to its local browser path.
"""
from __future__ import annotations

import logging
from typing import Optional

import httpx

from . import brd_secrets, budget

log = logging.getLogger(__name__)

BRD_ENDPOINT = "https://api.brightdata.com/request"
# Web Unlocker on leboncoin is intermittent: usually 2-5s, occasionally
# 60-100s. 45s upper bound + 1 retry caps a single fetch at ~90s instead
# of the previous 270s worst case (90 × 3 retries).
DEFAULT_TIMEOUT = 45.0
DEFAULT_RETRIES = 1

# Markers that signal the WAF won this round despite a 200 status.
# We treat them as soft failures so the caller can retry / fall back.
_BLOCK_MARKERS = (
    "captcha-delivery.com",
    "datadome.co/captcha",
    'name="captcha"',
    "Pardon Our Interruption",
)


class BRDError(RuntimeError):
    """Raised when Web Unlocker returns a definitive failure."""


class BRDCaptchaError(BRDError):
    """BD's own anti-captcha solver gave up. Retrying same zone won't help —
    target is using a captcha BD can't currently solve (e.g. new GeeTest,
    HCaptcha invisible). Switch zone, enable premium, or fall back."""


class BRDConfigError(BRDError):
    """Zone misconfiguration (whitelist, quota, billing, auth). Retrying
    won't help — surface immediately."""


class BRDRobotsError(BRDError):
    """The zone honours the target's robots.txt and this path is disallowed.

    Deterministic per (zone, path): every retry returns the same refusal, so
    the caller must switch transport rather than loop. Lift it by turning off
    robots.txt compliance on the BrightData zone.
    """


# Web Unlocker bills per *successful* request (~$0.0015 at the $1.50/CPM
# tier). `budget` owns the counter so one ceiling can cover both paid
# transports (see budget.check() at the top of each fetch below).
def billable_requests() -> int:
    """Successful Web Unlocker requests since this process started."""
    return budget.unlocker_requests()


def _count_billable() -> None:
    budget.add_unlocker_request()


def is_enabled() -> bool:
    return bool(brd_secrets.get("BRD_TOKEN"))


def _zone() -> str:
    return brd_secrets.get("BRD_ZONE") or "lbcscraper"


def _token() -> str:
    tok = brd_secrets.get("BRD_TOKEN")
    if not tok:
        raise BRDError("BRD_TOKEN not set")
    return tok


def looks_blocked(html: str) -> bool:
    if not html or len(html) < 5_000:
        return True
    lo = html.lower()
    return any(m.lower() in lo for m in _BLOCK_MARKERS)


async def fetch_html(
    url: str,
    *,
    country: str = "fr",
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
    client: Optional[httpx.AsyncClient] = None,
) -> str:
    """Fetch ``url`` through Web Unlocker, returning raw HTML.

    Always requests format="raw": BRD returns the server's response without
    executing JavaScript. Fast, cheap, and enough for SSR sites like
    leboncoin that embed their data in __NEXT_DATA__. Full-CSR sites are
    handled via their internal JSON APIs instead (see `fetch_post_json`).

    Raises ``BRDError`` if every attempt yields either a non-2xx response
    or a body that still contains a captcha challenge, or ``BudgetExceeded``
    when the session ceiling is already reached (nothing is sent).
    """
    budget.check()
    payload: dict = {"zone": _zone(), "url": url, "format": "raw", "country": country}
    headers = {
        "Authorization": f"Bearer {_token()}",
        "Content-Type": "application/json",
    }

    owns_client = client is None
    cx = client or httpx.AsyncClient(timeout=timeout, http2=False)
    try:
        last_err: Optional[str] = None
        for attempt in range(1, retries + 2):
            try:
                r = await cx.post(BRD_ENDPOINT, json=payload, headers=headers, timeout=timeout)
            except httpx.HTTPError as e:
                last_err = f"http_error: {e!r}"
                log.warning("brd attempt %d/%d %s failed: %s",
                            attempt, retries + 1, url, last_err)
                continue

            # Inspect BD signalling headers. Web Unlocker uses several
            # conventions across endpoints/versions, so check all known:
            #   x-brd-error / x-brd-err-msg → human message
            #   x-brd-error-code / x-brd-err-code → machine code
            #   x-brd-status-code → upstream HTTP status BD observed
            brd_err = (
                r.headers.get("x-brd-error")
                or r.headers.get("x-brd-err-msg")
            )
            brd_err_code = (
                r.headers.get("x-brd-error-code")
                or r.headers.get("x-brd-err-code")
            )
            brd_upstream = r.headers.get("x-brd-status-code")
            body_len = len(r.text or "")

            # Verbose attempt log so users can diagnose without enabling DEBUG.
            log.info(
                "brd attempt %d/%d url=%s http=%s bd_status=%s body=%dB err_code=%s err=%s",
                attempt, retries + 1, url, r.status_code, brd_upstream,
                body_len, brd_err_code or "-", (brd_err or "-")[:160],
            )

            if brd_err_code:
                code = brd_err_code.lower()
                if "robots" in code:
                    raise BRDRobotsError(
                        f"brd_robots_disallowed code={brd_err_code} url={url} — "
                        f"disable robots.txt compliance on zone '{_zone()}'"
                    )
                # Captcha-solver gave up (resolve_failed_*, captcha_*, geetest, hcaptcha).
                # Caller should switch backend or zone — retry won't help.
                if (
                    "resolve_failed" in code
                    or "captcha" in code
                    or "geetest" in code
                    or "hcaptcha" in code
                ):
                    raise BRDCaptchaError(
                        f"brd_captcha_unsolved code={brd_err_code} msg={brd_err}"
                    )
                # Whitelist / quota / billing / auth (client_*) — no point retrying.
                if code.startswith("client_") or "forbidden" in code or "auth" in code:
                    raise BRDConfigError(
                        f"brd_config_error code={brd_err_code} msg={brd_err}"
                    )
                # Anything else (upstream 5xx, transient) → retry.
                last_err = f"brd_err_code={brd_err_code} msg={brd_err}"
                continue

            if r.status_code >= 500:
                last_err = f"brd_5xx:{r.status_code}"
                continue
            if r.status_code >= 400:
                # 4xx is configuration / target — retrying won't help.
                raise BRDError(f"brd {r.status_code}: {r.text[:300]}")
            html = r.text
            if looks_blocked(html):
                last_err = f"blocked_marker (body={body_len}B)"
                log.warning("brd attempt %d: blocked content (%d bytes)", attempt, body_len)
                continue
            _count_billable()
            return html
        raise BRDError(f"web unlocker exhausted retries: {last_err}")
    finally:
        if owns_client:
            await cx.aclose()


# BD's "immediate access mode" honours the target's robots.txt and returns a
# 200 whose body is a plain-text refusal. leboncoin disallows `/finder/` in
# robots.txt, so the JSON API gets this ~50% of the time. The refusal is NOT
# billed (pay-for-success), so we just retry until one slips through. To make
# it deterministic instead, disable robots.txt compliance on the BD zone.
_ROBOTS_REFUSAL = "not available for immediate"


async def fetch_post_json(
    url: str,
    body: str,
    target_headers: dict,
    *,
    country: str = "fr",
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = 8,
    client: Optional[httpx.AsyncClient] = None,
) -> str:
    """POST ``body`` to ``url`` through Web Unlocker, returning the raw response.

    BD's residential/no-KYC proxy refuses POST, and its Web Unlocker honours
    the target robots.txt — leboncoin's `/finder/` JSON API is disallowed, so
    each attempt has ~50% chance of a (non-billed) robots refusal. We retry up
    to ``retries`` times; in practice 2-4 attempts land a real response.
    """
    budget.check()
    payload: dict = {
        "zone": _zone(),
        "url": url,
        "format": "raw",
        "country": country,
        "method": "POST",
        "body": body,
        "headers": target_headers,
    }
    headers = {
        "Authorization": f"Bearer {_token()}",
        "Content-Type": "application/json",
    }
    owns_client = client is None
    cx = client or httpx.AsyncClient(timeout=timeout, http2=False)
    try:
        last_err: Optional[str] = None
        for attempt in range(1, retries + 1):
            try:
                r = await cx.post(BRD_ENDPOINT, json=payload, headers=headers, timeout=timeout)
            except httpx.HTTPError as e:
                last_err = f"http_error: {e!r}"
                continue

            brd_err_code = (
                r.headers.get("x-brd-error-code") or r.headers.get("x-brd-err-code")
            )
            if brd_err_code:
                code = brd_err_code.lower()
                # ub_bad_endpoint_robots is the header form of the same
                # intermittent refusal `_ROBOTS_REFUSAL` catches in the body.
                # It is not billed and often clears on the next attempt, so
                # retry it — but surface it as BRDRobotsError once the budget
                # is spent, since "the zone honours robots.txt" is actionable
                # and "exhausted retries" is not.
                if "robots" in code:
                    last_err = f"robots_disallowed code={brd_err_code}"
                    log.info("brd post robots refusal %d/%d url=%s", attempt, retries, url)
                    continue
                if code.startswith("client_") or "forbidden" in code or "auth" in code:
                    raise BRDConfigError(f"brd_config_error code={brd_err_code}")
                last_err = f"brd_err_code={brd_err_code}"
                continue
            if r.status_code >= 500:
                last_err = f"brd_5xx:{r.status_code}"
                continue
            if r.status_code >= 400:
                raise BRDError(f"brd {r.status_code}: {r.text[:300]}")

            text = r.text
            # Robots refusal arrives as a 200 with a plain-text body — retry.
            if _ROBOTS_REFUSAL in text[:200] or "Request Failed" in text[:80]:
                last_err = f"robots_refusal (attempt {attempt})"
                log.info("brd post robots refusal %d/%d url=%s", attempt, retries, url)
                continue
            _count_billable()
            return text
        if last_err and "robots" in last_err:
            raise BRDRobotsError(
                f"{url} still refused after {retries} attempts ({last_err}). "
                f"Disable robots.txt compliance on zone '{_zone()}' to make this "
                f"endpoint deterministic."
            )
        raise BRDError(f"web unlocker POST exhausted retries: {last_err}")
    finally:
        if owns_client:
            await cx.aclose()


PROBE_URL = "https://geo.brdtest.com/mygeo.json"


async def probe(timeout: float = 30.0) -> tuple[bool, str]:
    """One Web Unlocker request to BrightData's own diagnostic page.

    For the admin's « Tester » button: it proves the token and the zone work
    together. A single attempt, no retry, counted like any billable request
    (≈ $0.0015). Raises ``BudgetExceeded`` when the daily ceiling is reached.
    The returned text never holds the token.
    """
    budget.check()
    payload = {"zone": _zone(), "url": PROBE_URL, "format": "raw", "country": "fr"}
    headers = {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout) as cx:
        r = await cx.post(BRD_ENDPOINT, json=payload, headers=headers)
    _count_billable()
    error = r.headers.get("x-brd-error") or r.headers.get("x-brd-err-msg")
    if r.status_code >= 400 or error:
        return False, f"HTTP {r.status_code}" + (f" : {error[:200]}" if error else "")
    try:
        country = str(r.json().get("country") or "?").upper()
    except ValueError:
        return False, "réponse inattendue de BrightData"
    return True, f"zone {_zone()} : sortie en {country}"
