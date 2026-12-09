"""Fingerprint sanity check — no LBC traffic.

Visits a few public bot-detection sondes and dumps screenshots so you
can inspect the result through noVNC or scp. Useful to confirm the
browser pool doesn't leak `navigator.webdriver`, headless markers, or
locale/TZ mismatches before pointing the scraper at production sites.

Run with the browser visible:
    DISPLAY=:99 HEADLESS=false .venv/bin/python scripts/check_stealth.py
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_scraper.browser import get_pool, human_pause

PROBES = [
    ("sannysoft", "https://bot.sannysoft.com/"),
    ("creepjs",   "https://abrahamjuliot.github.io/creepjs/"),
    ("amiunique", "https://amiunique.org/fingerprint"),
]

OUT = Path("artifacts/stealth")


async def main():
    OUT.mkdir(parents=True, exist_ok=True)
    pool = get_pool()
    for name, url in PROBES:
        print(f"[*] {name} -> {url}")
        async with pool.page() as page:
            await page.goto(url, wait_until="domcontentloaded", timeout=45000)
            await human_pause(2500, 4000)
            try:
                await page.wait_for_load_state("networkidle", timeout=10000)
            except Exception:
                pass
            # CreepJS keeps computing in workers long after networkidle.
            # Wait until the "FP ID:" stops saying "Computing...".
            if "creepjs" in url:
                try:
                    await page.wait_for_function(
                        "() => !document.body.innerText.includes('Computing...')",
                        timeout=30000,
                    )
                except Exception:
                    pass
                await human_pause(2000, 3000)
                text = await page.evaluate("() => document.body.innerText")
                import re
                # CreepJS shows lines like:
                #   "Trust Score: 72.5% (medium)"
                #   "Lies (3): WorkerNavigator.userAgent ..."
                #   "headless: 0/8" / "stealth: 0/9"
                for pat in [
                    r"Trust Score[^\n]*",
                    r"Lies\s*\(\d+\)[^\n]*",
                    r"headless\s*\d+/\d+",
                    r"stealth\s*\d+/\d+",
                    r"resistance:[^\n]+",
                    r"FP ID:\s*\S+",
                ]:
                    for m in re.findall(pat, text, flags=re.IGNORECASE):
                        print(f"    {m.strip()}")
                # Save full text dump too, for forensic inspection
                Path("artifacts/stealth/creepjs.txt").write_text(text)
            shot = OUT / f"{name}.png"
            await page.screenshot(path=str(shot), full_page=True)
            print(f"    -> {shot}")
            # Pull a few key signals from sannysoft if present
            if name == "sannysoft":
                rows = await page.evaluate(
                    "() => Array.from(document.querySelectorAll('table tr'))"
                    ".map(r => r.innerText.trim()).filter(Boolean)"
                )
                for r in rows[:25]:
                    print("    " + r.replace("\n", " | "))
    await pool.stop()


if __name__ == "__main__":
    asyncio.run(main())
