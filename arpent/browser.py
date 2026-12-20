"""Warm patchright browser context shared across adapters.

Stealth choices (cumulative effect matters more than any single one):

1. **Patchright** instead of vanilla playwright. Drops `--enable-automation`,
   patches `navigator.webdriver`, masks the Runtime.enable CDP probe used
   by Cloudflare/DataDome, and forwards the real Chrome user agent /
   client hints (no "HeadlessChrome").

2. **Real Chrome channel** when available (`channel="chrome"`). The
   chromium-for-testing build leaks distinctive flags in `navigator.userAgent`
   and TLS fingerprint (JA3). Falls back to bundled chromium otherwise.

3. **Headed under Xvfb**, not `headless=true`. Headless chromium still
   answers True to a handful of detection heuristics (missing
   chrome.runtime, off-screen workers, image decoding timing). Setting
   `DISPLAY=:99` + `HEADLESS=false` is the production-grade combo.

4. **Persistent profile** (`launch_persistent_context`) so cookies,
   localStorage, IndexedDB, and any anti-bot solve survive restarts.
   First successful page load is the expensive one; subsequent visits
   inherit the trusted state.

5. **Locale + timezone consistency.** fr-FR / Europe/Paris matches a
   French residential IP. Mismatched locale/TZ vs. IP geo is one of the
   cheapest detection signals.

6. **Realistic viewport** + device scale factor of 1. Avoid the
   1280×720 default that screams "default playwright".

7. **No global resource blocking.** Blocking all images / fonts / CSS
   is a strong bot tell — DataDome flags it. We only block known
   analytics/telemetry endpoints (see `_TRACKERS`).

8. **No webdriver flag injection** at runtime — patchright handles this
   at the protocol layer, which is more thorough than `add_init_script`.

9. **HTTP/2 preserved** (no `--disable-http2`) — bots often downgrade.
"""
from __future__ import annotations

import asyncio
import os
import random
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from patchright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    Route,
    async_playwright,
)

from . import paths

# Telemetry/analytics endpoints we silently drop. Conservative list —
# kept narrow because over-blocking is itself a detection signal.
_TRACKERS = re.compile(
    r"(google-analytics\.com|googletagmanager\.com|doubleclick\.net|"
    r"hotjar\.com|amplitude\.com|segment\.io|mixpanel\.com|"
    r"facebook\.net/.*?/fbevents\.js|sentry\.io/api/.+/envelope)"
)


# A small pool of plausible Chrome UAs on Linux desktop. We pick one
# per profile so successive runs from the same profile look consistent.
# Real Chrome auto-sets the UA when channel="chrome" is used, so this is
# only applied when we fall back to bundled chromium.
_FALLBACK_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


class BrowserPool:
    def __init__(
        self,
        headless: bool = False,
        user_data_dir: Optional[str] = None,
        locale: str = "fr-FR",
        timezone: str = "Europe/Paris",
        proxy: Optional[dict] = None,
        viewport: tuple[int, int] = (1366, 768),
    ):
        self.headless = headless
        # The profile keeps the anti-bot cookies: an install from before the
        # rename keeps its own until the new folder exists.
        self.user_data_dir = user_data_dir or str(paths.prefer(
            Path.home() / ".cache" / "arpent" / "profile",
            Path.home() / ".cache" / "mcp-scraper" / "profile",
        ))
        self.locale = locale
        self.timezone = timezone
        self.proxy = proxy
        self.viewport = viewport
        self._pw: Optional[Playwright] = None
        self._ctx: Optional[BrowserContext] = None
        self._lock = asyncio.Lock()

    async def start(self) -> None:
        if self._ctx:
            return
        async with self._lock:
            if self._ctx:
                return
            Path(self.user_data_dir).mkdir(parents=True, exist_ok=True)
            pw = self._pw = await async_playwright().start()

            launch_kwargs: dict = {
                "user_data_dir": self.user_data_dir,
                "headless": self.headless,
                "locale": self.locale,
                "timezone_id": self.timezone,
                "viewport": {"width": self.viewport[0], "height": self.viewport[1]},
                "device_scale_factor": 1,
                "color_scheme": "no-preference",
                "ignore_https_errors": False,  # legit browsers don't, leave default
                "args": [
                    "--disable-blink-features=AutomationControlled",
                    "--disable-features=IsolateOrigins,site-per-process",
                    "--no-first-run",
                    "--no-default-browser-check",
                    # Software WebGL via SwiftShader. Xvfb has no GPU, so
                    # without these the page sees "Canvas has no webgl context"
                    # which is a hard bot tell on creepjs/DataDome.
                    "--use-gl=angle",
                    "--use-angle=swiftshader",
                    "--enable-unsafe-swiftshader",
                    "--ignore-gpu-blocklist",
                    # Block WebRTC IP leak — without this, WebRTC STUN reveals
                    # the real server IP even when a proxy is active.
                    "--disable-webrtc-hw-encoding",
                    "--disable-webrtc-hw-decoding",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
                ],
            }
            if self.proxy:
                launch_kwargs["proxy"] = self.proxy

            # Prefer real Chrome (better TLS/JA3 fingerprint than CfT).
            try:
                self._ctx = await pw.chromium.launch_persistent_context(
                    channel="chrome",
                    **launch_kwargs,
                )
            except Exception:
                try:
                    self._ctx = await pw.chromium.launch_persistent_context(
                        user_agent=_FALLBACK_UA,
                        **launch_kwargs,
                    )
                except Exception:
                    # No browser started: stop the driver too, or each retry
                    # leaves one more node process running.
                    self._pw = None
                    try:
                        await pw.stop()
                    except Exception:
                        pass
                    raise

            # Suppress WebRTC at JS layer — belt-and-suspenders alongside
            # the --force-webrtc-ip-handling-policy Chrome flag above.
            await self._ctx.add_init_script("""
                Object.defineProperty(navigator, 'mediaDevices', {
                    get: () => ({
                        getUserMedia: () => Promise.reject(new DOMException('NotAllowedError')),
                        enumerateDevices: () => Promise.resolve([]),
                        addEventListener: () => {},
                        removeEventListener: () => {},
                    })
                });
                if (window.RTCPeerConnection) {
                    const _orig = window.RTCPeerConnection;
                    window.RTCPeerConnection = function(cfg, ...args) {
                        if (cfg && cfg.iceServers) cfg.iceServers = [];
                        return new _orig(cfg, ...args);
                    };
                    Object.assign(window.RTCPeerConnection, _orig);
                }
            """)

            # Drop only telemetry; everything else stays so the site
            # renders identically to a human's session.
            await self._ctx.route("**/*", _maybe_block_tracker)

    async def stop(self) -> None:
        async with self._lock:
            if self._ctx:
                try:
                    await self._ctx.close()
                except Exception:
                    pass
                self._ctx = None
            if self._pw:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
                self._pw = None

    def _context(self) -> BrowserContext:
        """The open context, or an error when a concurrent `stop()` closed it
        between `start()` and its use."""
        if self._ctx is None:
            raise RuntimeError("browser context closed")
        return self._ctx

    @asynccontextmanager
    async def page(self) -> AsyncIterator[Page]:
        await self.start()
        try:
            p = await self._context().new_page()
        except Exception:
            # Context was closed externally — reset and reopen.
            async with self._lock:
                self._ctx = None
            if self._pw:
                try:
                    await self._pw.stop()
                except Exception:
                    pass
                self._pw = None
            await self.start()
            p = await self._context().new_page()
        try:
            yield p
        finally:
            try:
                await p.close()
            except Exception:
                pass


async def _maybe_block_tracker(route: Route) -> None:
    if _TRACKERS.search(route.request.url):
        try:
            await route.abort()
            return
        except Exception:
            pass
    try:
        await route.continue_()
    except Exception:
        pass


# ---------- human-shaped interaction helpers ----------

async def human_pause(min_ms: int = 250, max_ms: int = 900) -> None:
    """Tiny random sleep — use between actions to break uniform timing."""
    await asyncio.sleep(random.uniform(min_ms, max_ms) / 1000.0)


async def human_scroll(page: Page, steps: int = 4) -> None:
    """Slow, jittered scroll to trigger lazy-loaded content the way a
    person would. Behavioral classifiers (DataDome) flag instantaneous
    scroll-to-bottom; this mimics inertia."""
    for _ in range(steps):
        dy = random.randint(280, 520)
        await page.mouse.wheel(0, dy)
        await human_pause(180, 520)


async def human_move(page: Page) -> None:
    """A couple of mouse moves to the visible area. Cheap and helps
    behavioral checks that score 'did the cursor ever move'."""
    w, h = await page.evaluate(
        "() => [Math.min(window.innerWidth, 1366), Math.min(window.innerHeight, 768)]"
    )
    for _ in range(random.randint(2, 4)):
        x = random.randint(80, max(120, int(w) - 80))
        y = random.randint(80, max(120, int(h) - 80))
        await page.mouse.move(x, y, steps=random.randint(8, 18))
        await human_pause(80, 220)


_pool: Optional[BrowserPool] = None


def _ensure_display() -> None:
    """Set DISPLAY if unset and Xvfb is running on :99."""
    if os.getenv("DISPLAY"):
        return
    import subprocess
    try:
        result = subprocess.run(["pgrep", "-a", "Xvfb"], capture_output=True, text=True)
        for line in result.stdout.splitlines():
            if ":99" in line:
                os.environ["DISPLAY"] = ":99"
                return
    except Exception:
        pass


def get_pool() -> BrowserPool:
    global _pool
    if _pool is None:
        _ensure_display()
        _pool = BrowserPool(
            headless=os.getenv("HEADLESS", "false").lower() == "true",
            locale=os.getenv("LOCALE", "fr-FR"),
            timezone=os.getenv("TIMEZONE", "Europe/Paris"),
            proxy=_load_proxy_from_env(),
        )
    return _pool


def _load_proxy_from_env() -> Optional[dict]:
    server = os.getenv("PROXY_SERVER")
    if not server:
        return None
    proxy: dict = {"server": server}
    if os.getenv("PROXY_USERNAME"):
        proxy["username"] = os.environ["PROXY_USERNAME"]
    if os.getenv("PROXY_PASSWORD"):
        proxy["password"] = os.environ["PROXY_PASSWORD"]
    return proxy
