"""Page lifecycle with a fake browser context."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from arpent.browser import BrowserPool


@pytest.mark.parametrize("stale", [False, True])
async def test_page_retries_a_closed_context_and_always_closes_the_page(monkeypatch, stale):
    pool = BrowserPool()
    context, page = AsyncMock(), AsyncMock()
    context.new_page.side_effect = [RuntimeError("closed"), page] if stale else [page]

    async def start():
        assert pool._ctx is None
        pool._ctx = context

    monkeypatch.setattr(pool, "start", start)
    with pytest.raises(ValueError, match="caller"):
        async with pool.page() as opened:
            assert opened is page
            raise ValueError("caller")
    assert context.new_page.await_count == (2 if stale else 1)
    page.close.assert_awaited_once()
