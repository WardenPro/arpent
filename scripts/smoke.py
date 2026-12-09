"""Smoke test: list adapters, run one search, fetch one listing."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_scraper.adapters import registry  # noqa: E402
from mcp_scraper.browser import get_pool  # noqa: E402


async def main():
    print("[*] adapters:", [a.id for a in registry.all()])
    adapter = registry.get("leboncoin")
    query = sys.argv[1] if len(sys.argv) > 1 else "iphone"

    result = await adapter.search(query=query, limit=5)
    print(f"[+] search '{query}' -> {len(result.listings)} listings (total={result.total})")
    for l in result.listings[:3]:
        price = l.price.amount if l.price else None
        print(f"    - [{l.id}] {l.title!r} {price}€ {l.url}")

    if result.listings:
        first_url = result.listings[0].url
        detail = await adapter.get_detail(first_url)
        print(f"[+] detail: {detail.title!r}")
        print(f"    desc: {(detail.description or '')[:120]!r}")
        print(f"    attrs: {list(detail.attributes.keys())[:10]}")

    await get_pool().stop()


if __name__ == "__main__":
    asyncio.run(main())
