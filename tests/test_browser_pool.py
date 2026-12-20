"""BrowserPool and its helpers, without a real browser.

Patchright is replaced by doubles (`World`): `async_playwright()` hands out a
fake driver whose `chromium.launch_persistent_context` returns a fake context,
whose `new_page` returns a fake page. Each double records what was asked of it,
so the tests read what the pool launched, reused, closed and stopped.
"""
from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arpent import browser
from arpent.browser import BrowserPool


class FakePage:
    def __init__(self, fail_close: bool = False, size: tuple[int, int] = (1366, 768)) -> None:
        self.closed = False
        self.fail_close = fail_close
        self.size = size
        self.wheels: list[tuple[int, int]] = []
        self.moves: list[tuple[int, int, int]] = []
        self.mouse = SimpleNamespace(wheel=self._wheel, move=self._move)

    async def close(self) -> None:
        self.closed = True
        if self.fail_close:
            raise RuntimeError("Target page has been closed")

    async def evaluate(self, script: str) -> list[int]:
        return list(self.size)

    async def _wheel(self, dx: int, dy: int) -> None:
        self.wheels.append((dx, dy))

    async def _move(self, x: int, y: int, steps: int) -> None:
        self.moves.append((x, y, steps))


class FakeContext:
    def __init__(self, world: World, kwargs: dict[str, Any]) -> None:
        self.world = world
        self.kwargs = kwargs
        self.pages: list[FakePage] = []
        self.init_scripts: list[str] = []
        self.routes: list[tuple[str, Any]] = []
        self.closed = False

    async def add_init_script(self, script: str) -> None:
        self.init_scripts.append(script)

    async def route(self, pattern: str, handler: Any) -> None:
        self.routes.append((pattern, handler))

    async def new_page(self) -> FakePage:
        if self.closed:
            raise RuntimeError("Target page, context or browser has been closed")
        page = FakePage(fail_close=self.world.fail_page_close)
        self.pages.append(page)
        return page

    async def close(self) -> None:
        self.closed = True
        if self.world.fail_ctx_close:
            raise RuntimeError("context already gone")


class FakeDriver:
    """What `async_playwright().start()` returns."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.stopped = False
        self.launches: list[dict[str, Any]] = []
        self.chromium = SimpleNamespace(launch_persistent_context=self._launch)

    async def _launch(self, **kwargs: Any) -> FakeContext:
        self.launches.append(kwargs)
        # Let a concurrent caller run while the browser "starts".
        await asyncio.sleep(0)
        if kwargs.get("channel") == "chrome" and not self.world.chrome_installed:
            raise RuntimeError("Chromium distribution 'chrome' is not found")
        if self.world.launch_fails:
            raise RuntimeError("browser crashed on launch")
        ctx = FakeContext(self.world, kwargs)
        self.world.contexts.append(ctx)
        return ctx

    async def stop(self) -> None:
        self.stopped = True
        if self.world.fail_driver_stop:
            raise RuntimeError("driver already exited")


class World:
    def __init__(self) -> None:
        self.drivers: list[FakeDriver] = []
        self.contexts: list[FakeContext] = []
        self.chrome_installed = True
        self.launch_fails = False
        self.fail_page_close = False
        self.fail_ctx_close = False
        self.fail_driver_stop = False

    def async_playwright(self) -> SimpleNamespace:
        async def start() -> FakeDriver:
            driver = FakeDriver(self)
            self.drivers.append(driver)
            return driver

        return SimpleNamespace(start=start)


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch) -> World:
    w = World()
    monkeypatch.setattr(browser, "async_playwright", w.async_playwright)
    return w


@pytest.fixture
def pool(tmp_path: Path) -> BrowserPool:
    return BrowserPool(user_data_dir=str(tmp_path / "profile" / "nested"))


# ---------- start → page() → stop() ----------

async def test_page_starts_the_browser_yields_a_page_and_closes_it(
    world: World, pool: BrowserPool, tmp_path: Path
) -> None:
    async with pool.page() as page:
        assert len(world.drivers) == 1
        assert len(world.contexts) == 1
        ctx = world.contexts[0]
        assert ctx.pages == [page]
        assert not page.closed
    assert page.closed
    # The profile folder is created before the launch.
    assert (tmp_path / "profile" / "nested").is_dir()


async def test_start_launches_real_chrome_with_the_stealth_settings(
    world: World, tmp_path: Path
) -> None:
    pool = BrowserPool(
        headless=True,
        user_data_dir=str(tmp_path / "p"),
        locale="en-GB",
        timezone="Europe/London",
        viewport=(1440, 900),
    )
    await pool.start()
    (launch,) = world.drivers[0].launches
    assert launch["channel"] == "chrome"
    assert "user_agent" not in launch  # real Chrome sets its own
    assert "proxy" not in launch
    assert launch["user_data_dir"] == str(tmp_path / "p")
    assert launch["headless"] is True
    assert launch["locale"] == "en-GB"
    assert launch["timezone_id"] == "Europe/London"
    assert launch["viewport"] == {"width": 1440, "height": 900}
    assert launch["device_scale_factor"] == 1
    assert launch["color_scheme"] == "no-preference"
    assert launch["ignore_https_errors"] is False
    assert "--disable-blink-features=AutomationControlled" in launch["args"]
    assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in launch["args"]
    assert "--use-angle=swiftshader" in launch["args"]

    ctx = world.contexts[0]
    (script,) = ctx.init_scripts
    assert "RTCPeerConnection" in script and "mediaDevices" in script
    assert ctx.routes == [("**/*", browser._maybe_block_tracker)]


async def test_the_proxy_is_passed_to_the_launch(world: World, tmp_path: Path) -> None:
    proxy = {"server": "http://proxy:8080", "username": "u", "password": "p"}
    pool = BrowserPool(user_data_dir=str(tmp_path / "p"), proxy=proxy)
    await pool.start()
    assert world.drivers[0].launches[0]["proxy"] == proxy


async def test_falls_back_to_bundled_chromium_when_chrome_is_missing(
    world: World, pool: BrowserPool
) -> None:
    world.chrome_installed = False
    async with pool.page() as page:
        pass
    chrome, bundled = world.drivers[0].launches
    assert chrome["channel"] == "chrome"
    assert "channel" not in bundled
    assert bundled["user_agent"] == browser._FALLBACK_UA
    assert bundled["user_data_dir"] == chrome["user_data_dir"]
    assert len(world.drivers) == 1  # same driver for both attempts
    assert world.contexts[0].pages == [page]


async def test_a_failed_launch_stops_its_driver(world: World, pool: BrowserPool) -> None:
    """Neither Chrome nor bundled chromium starts: the error reaches the caller
    and the driver started for the launch is stopped, not left running for each
    retry to add another."""
    world.launch_fails = True
    for _ in range(2):
        with pytest.raises(RuntimeError, match="crashed on launch"):
            await pool.start()
    assert [d.stopped for d in world.drivers] == [True, True]
    assert pool._pw is None and pool._ctx is None

    world.launch_fails = False
    async with pool.page():
        pass
    assert len(world.drivers) == 3 and not world.drivers[2].stopped


async def test_a_failed_launch_still_raises_when_the_driver_will_not_stop(
    world: World, pool: BrowserPool
) -> None:
    world.launch_fails = True
    world.fail_driver_stop = True
    with pytest.raises(RuntimeError, match="crashed on launch"):
        await pool.start()
    assert world.drivers[0].stopped
    assert pool._pw is None


async def test_stop_closes_the_context_and_the_driver(world: World, pool: BrowserPool) -> None:
    await pool.start()
    await pool.stop()
    assert world.contexts[0].closed
    assert world.drivers[0].stopped
    assert pool._ctx is None and pool._pw is None


async def test_stop_swallows_close_errors_and_still_resets(
    world: World, pool: BrowserPool
) -> None:
    await pool.start()
    world.fail_ctx_close = True
    world.fail_driver_stop = True
    await pool.stop()
    assert world.contexts[0].closed and world.drivers[0].stopped
    assert pool._ctx is None and pool._pw is None


async def test_stop_before_start_and_twice_is_harmless(world: World, pool: BrowserPool) -> None:
    await pool.stop()
    await pool.start()
    await pool.stop()
    await pool.stop()
    assert len(world.drivers) == 1 and len(world.contexts) == 1


async def test_page_after_stop_starts_a_fresh_browser(world: World, pool: BrowserPool) -> None:
    async with pool.page():
        pass
    await pool.stop()
    async with pool.page() as page:
        pass
    assert len(world.drivers) == 2 and len(world.contexts) == 2
    assert world.contexts[1].pages == [page]
    assert not world.contexts[1].closed


# ---------- reuse and limits ----------

async def test_successive_pages_reuse_the_warm_context(world: World, pool: BrowserPool) -> None:
    for _ in range(3):
        async with pool.page():
            pass
    assert len(world.drivers) == 1 and len(world.contexts) == 1
    assert len(world.contexts[0].pages) == 3
    assert all(p.closed for p in world.contexts[0].pages)
    assert not world.contexts[0].closed  # the context outlives its pages


async def test_start_is_idempotent(world: World, pool: BrowserPool) -> None:
    await pool.start()
    await pool.start()
    assert len(world.drivers) == 1 and len(world.contexts) == 1


async def test_concurrent_starts_launch_a_single_browser(
    world: World, pool: BrowserPool
) -> None:
    """The lock's second check: callers that waited on the first launch find
    the context open and do not launch another."""
    await asyncio.gather(*(pool.start() for _ in range(5)))
    assert len(world.drivers) == 1
    assert len(world.drivers[0].launches) == 1


async def test_concurrent_pages_share_one_context_without_a_cap(
    world: World, pool: BrowserPool
) -> None:
    """The pool is one context, not a bounded set of browsers: pages opened at
    the same time are all tabs of it, and none waits for another to close."""
    opened: list[FakePage] = []
    all_open = asyncio.Event()

    async def use() -> None:
        async with pool.page() as page:
            opened.append(page)
            if len(opened) == 4:
                all_open.set()
            await asyncio.wait_for(all_open.wait(), timeout=1)
            assert not page.closed

    await asyncio.gather(*(use() for _ in range(4)))
    assert len(world.drivers) == 1 and len(world.contexts) == 1
    assert sorted(map(id, world.contexts[0].pages)) == sorted(map(id, opened))
    assert all(p.closed for p in opened)


# ---------- pages are closed ----------

async def test_the_page_is_closed_when_the_body_raises(world: World, pool: BrowserPool) -> None:
    with pytest.raises(ValueError, match="parse failed"):
        async with pool.page() as page:
            raise ValueError("parse failed")
    assert page.closed
    assert not world.contexts[0].closed


async def test_a_page_close_error_is_swallowed(world: World, pool: BrowserPool) -> None:
    world.fail_page_close = True
    async with pool.page() as page:
        result = "done"
    assert page.closed
    assert result == "done"


# ---------- a context closed under the pool ----------

async def test_page_reopens_a_context_closed_externally(world: World, pool: BrowserPool) -> None:
    """The browser window was closed (or crashed): new_page fails, the pool
    drops the dead context, stops its driver and launches a new browser."""
    await pool.start()
    world.contexts[0].closed = True
    async with pool.page() as page:
        pass
    assert len(world.drivers) == 2 and len(world.contexts) == 2
    assert world.drivers[0].stopped and not world.drivers[1].stopped
    assert world.contexts[1].pages == [page]
    assert pool._ctx is world.contexts[1]


async def test_page_reopens_even_if_the_old_driver_will_not_stop(
    world: World, pool: BrowserPool
) -> None:
    await pool.start()
    world.contexts[0].closed = True
    world.fail_driver_stop = True
    async with pool.page() as page:
        pass
    assert world.drivers[0].stopped
    assert world.contexts[1].pages == [page]


def _stop_right_after_start(pool: BrowserPool, times: int) -> None:
    """Make a concurrent `stop()` land between `page()`'s `start()` and its use
    of the context, on the first `times` starts."""
    real_start = pool.start
    left = [times]

    async def start() -> None:
        await real_start()
        if left[0] > 0:
            left[0] -= 1
            await pool.stop()

    pool.start = start  # type: ignore[method-assign]


async def test_page_recovers_from_one_concurrent_stop(world: World, pool: BrowserPool) -> None:
    _stop_right_after_start(pool, times=1)
    async with pool.page() as page:
        pass
    assert len(world.contexts) == 2
    assert world.contexts[0].closed
    assert world.contexts[1].pages == [page]


async def test_page_raises_when_stop_closes_the_reopened_context_too(
    world: World, pool: BrowserPool
) -> None:
    """Explicit error, not an AttributeError on None, when the context is gone
    again after the reopen."""
    _stop_right_after_start(pool, times=2)
    with pytest.raises(RuntimeError, match="browser context closed"):
        async with pool.page():
            pytest.fail("no page can be yielded")
    assert all(c.closed for c in world.contexts)
    assert all(c.pages == [] for c in world.contexts)


def test_context_raises_before_start(pool: BrowserPool) -> None:
    with pytest.raises(RuntimeError, match="^browser context closed$"):
        pool._context()


# ---------- profile folder ----------

def test_default_profile_is_under_the_arpent_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    assert BrowserPool().user_data_dir == str(tmp_path / ".cache" / "arpent" / "profile")


def test_default_profile_keeps_the_pre_rename_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    legacy = tmp_path / ".cache" / "mcp-scraper" / "profile"
    legacy.mkdir(parents=True)
    assert BrowserPool().user_data_dir == str(legacy)


def test_defaults(tmp_path: Path) -> None:
    pool = BrowserPool(user_data_dir=str(tmp_path))
    assert pool.headless is False
    assert (pool.locale, pool.timezone) == ("fr-FR", "Europe/Paris")
    assert pool.viewport == (1366, 768)
    assert pool.proxy is None
    # Nothing is started before the first page: no driver, no context.
    assert pool._pw is None and pool._ctx is None


# ---------- tracker blocking ----------

class FakeRoute:
    def __init__(self, url: str, fail_abort: bool = False, fail_continue: bool = False) -> None:
        self.request = SimpleNamespace(url=url)
        self.fail_abort = fail_abort
        self.fail_continue = fail_continue
        self.calls: list[str] = []

    async def abort(self) -> None:
        self.calls.append("abort")
        if self.fail_abort:
            raise RuntimeError("route already handled")

    async def continue_(self) -> None:
        self.calls.append("continue")
        if self.fail_continue:
            raise RuntimeError("route already handled")


@pytest.mark.parametrize("url", [
    "https://www.google-analytics.com/g/collect?v=2",
    "https://www.googletagmanager.com/gtm.js?id=GTM-X",
    "https://stats.g.doubleclick.net/r/collect",
    "https://static.hotjar.com/c/hotjar-1.js",
    "https://api2.amplitude.com/2/httpapi",
    "https://api.segment.io/v1/t",
    "https://api-js.mixpanel.com/track",
    "https://connect.facebook.net/fr_FR/fbevents.js",
    "https://o1.ingest.sentry.io/api/42/envelope/",
])
async def test_trackers_are_aborted(url: str) -> None:
    route = FakeRoute(url)
    await browser._maybe_block_tracker(route)  # type: ignore[arg-type]
    assert route.calls == ["abort"]


@pytest.mark.parametrize("url", [
    "https://www.leboncoin.fr/recherche?category=9",
    "https://img.leboncoin.fr/api/v1/image.jpg",
    "https://connect.facebook.net/fr_FR/sdk.js",
    "https://o1.ingest.sentry.io/api/42/store/",
])
async def test_other_requests_go_through(url: str) -> None:
    route = FakeRoute(url)
    await browser._maybe_block_tracker(route)  # type: ignore[arg-type]
    assert route.calls == ["continue"]


async def test_a_tracker_that_cannot_be_aborted_is_continued() -> None:
    route = FakeRoute("https://www.google-analytics.com/collect", fail_abort=True)
    await browser._maybe_block_tracker(route)  # type: ignore[arg-type]
    assert route.calls == ["abort", "continue"]


async def test_a_failed_continue_is_swallowed() -> None:
    route = FakeRoute("https://www.leboncoin.fr/", fail_continue=True)
    await browser._maybe_block_tracker(route)  # type: ignore[arg-type]
    assert route.calls == ["continue"]


# ---------- human-shaped helpers ----------

@pytest.fixture
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The delays the helpers asked for, without waiting for them."""
    recorded: list[float] = []

    async def sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(browser, "asyncio", SimpleNamespace(sleep=sleep))
    return recorded


async def test_human_pause_sleeps_within_its_bounds_in_seconds(sleeps: list[float]) -> None:
    await browser.human_pause(500, 500)
    for _ in range(50):
        await browser.human_pause()
    assert sleeps[0] == 0.5
    assert all(0.25 <= s <= 0.9 for s in sleeps[1:])


async def test_human_scroll_wheels_down_in_jittered_steps(sleeps: list[float]) -> None:
    page = FakePage()
    await browser.human_scroll(page, steps=6)  # type: ignore[arg-type]
    assert len(page.wheels) == 6
    assert all(dx == 0 and 280 <= dy <= 520 for dx, dy in page.wheels)
    assert len(sleeps) == 6 and all(0.18 <= s <= 0.52 for s in sleeps)


async def test_human_scroll_default_steps(sleeps: list[float]) -> None:
    page = FakePage()
    await browser.human_scroll(page)  # type: ignore[arg-type]
    assert len(page.wheels) == 4


async def test_human_move_stays_inside_the_window(sleeps: list[float]) -> None:
    for _ in range(30):
        page = FakePage(size=(1000, 600))
        await browser.human_move(page)  # type: ignore[arg-type]
        assert 2 <= len(page.moves) <= 4
        assert len(sleeps) == len(page.moves)
        for x, y, steps in page.moves:
            assert 80 <= x <= 920 and 80 <= y <= 520
            assert 8 <= steps <= 18
        assert all(0.08 <= s <= 0.22 for s in sleeps)
        sleeps.clear()


async def test_human_move_in_a_tiny_window_keeps_a_minimal_range(sleeps: list[float]) -> None:
    for _ in range(30):
        page = FakePage(size=(100, 50))
        await browser.human_move(page)  # type: ignore[arg-type]
        assert all(80 <= x <= 120 and 80 <= y <= 120 for x, y, _ in page.moves)


# ---------- display, proxy, shared pool ----------

def _pgrep(monkeypatch: pytest.MonkeyPatch, stdout: str | None) -> list[list[str]]:
    calls: list[list[str]] = []

    def run(cmd: list[str], **kwargs: Any) -> SimpleNamespace:
        calls.append(cmd)
        if stdout is None:
            raise FileNotFoundError("pgrep")
        return SimpleNamespace(stdout=stdout)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


def test_ensure_display_keeps_a_set_display(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DISPLAY", ":1")
    calls = _pgrep(monkeypatch, "123 Xvfb :99\n")
    browser._ensure_display()
    assert calls == []
    assert browser.os.environ["DISPLAY"] == ":1"


def test_ensure_display_finds_xvfb_on_99(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    calls = _pgrep(monkeypatch, "12 Xvfb :0 -screen 0\n34 Xvfb :99 -screen 0 1366x768x24\n")
    browser._ensure_display()
    assert calls == [["pgrep", "-a", "Xvfb"]]
    assert browser.os.environ["DISPLAY"] == ":99"


def test_ensure_display_leaves_it_unset_without_xvfb_on_99(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    _pgrep(monkeypatch, "12 Xvfb :0 -screen 0\n")
    browser._ensure_display()
    assert "DISPLAY" not in browser.os.environ


def test_ensure_display_survives_a_missing_pgrep(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DISPLAY", raising=False)
    _pgrep(monkeypatch, None)
    browser._ensure_display()
    assert "DISPLAY" not in browser.os.environ


@pytest.fixture
def no_proxy_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ("PROXY_SERVER", "PROXY_USERNAME", "PROXY_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_no_proxy_without_a_server(no_proxy_env: pytest.MonkeyPatch) -> None:
    no_proxy_env.setenv("PROXY_USERNAME", "u")
    assert browser._load_proxy_from_env() is None


def test_proxy_server_alone(no_proxy_env: pytest.MonkeyPatch) -> None:
    no_proxy_env.setenv("PROXY_SERVER", "http://p:1")
    assert browser._load_proxy_from_env() == {"server": "http://p:1"}


def test_proxy_with_credentials(no_proxy_env: pytest.MonkeyPatch) -> None:
    no_proxy_env.setenv("PROXY_SERVER", "http://p:1")
    no_proxy_env.setenv("PROXY_USERNAME", "u")
    no_proxy_env.setenv("PROXY_PASSWORD", "s3cret")
    assert browser._load_proxy_from_env() == {
        "server": "http://p:1", "username": "u", "password": "s3cret",
    }


def test_proxy_with_password_only(no_proxy_env: pytest.MonkeyPatch) -> None:
    no_proxy_env.setenv("PROXY_SERVER", "http://p:1")
    no_proxy_env.setenv("PROXY_PASSWORD", "s3cret")
    assert browser._load_proxy_from_env() == {"server": "http://p:1", "password": "s3cret"}


def test_get_pool_is_a_singleton_built_from_the_environment(
    no_proxy_env: pytest.MonkeyPatch,
) -> None:
    monkeypatch = no_proxy_env
    monkeypatch.setattr(browser, "_pool", None)
    monkeypatch.setenv("DISPLAY", ":1")
    monkeypatch.setenv("HEADLESS", "TRUE")
    monkeypatch.setenv("LOCALE", "en-US")
    monkeypatch.setenv("TIMEZONE", "America/New_York")
    monkeypatch.setenv("PROXY_SERVER", "http://p:1")
    pool = browser.get_pool()
    assert browser.get_pool() is pool
    assert pool.headless is True
    assert (pool.locale, pool.timezone) == ("en-US", "America/New_York")
    assert pool.proxy == {"server": "http://p:1"}


def test_get_pool_defaults(no_proxy_env: pytest.MonkeyPatch) -> None:
    monkeypatch = no_proxy_env
    monkeypatch.setattr(browser, "_pool", None)
    monkeypatch.setenv("DISPLAY", ":1")
    for name in ("HEADLESS", "LOCALE", "TIMEZONE"):
        monkeypatch.delenv(name, raising=False)
    pool = browser.get_pool()
    assert pool.headless is False
    assert (pool.locale, pool.timezone) == ("fr-FR", "Europe/Paris")
    assert pool.proxy is None


def test_get_pool_sets_the_display_on_first_use(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(browser, "_pool", None)
    called: list[bool] = []
    monkeypatch.setattr(browser, "_ensure_display", lambda: called.append(True))
    browser.get_pool()
    browser.get_pool()
    assert called == [True]
