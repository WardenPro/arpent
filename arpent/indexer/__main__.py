"""CLI: python -m arpent.indexer --department 74 [--kind for_sale]

A region is a comma-separated list — `--department 54,55,57,88 --kind for_rent`
sweeps Lorraine one department after another.

Set BRD_MAX_USD_PER_DAY in .env to cap what a sweep can spend; the run stops
cleanly at the ceiling and the checkpoint lets it resume tomorrow.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from .. import dotenv

# Before `area`: the store, the budget and the leboncoin adapter read their
# settings (ARPENT_CACHE_DB, BRD_*_USD_PER_*, ARPENT_PROXY_ATTEMPTS…) when they
# are imported, and a value that is only in `.env` must reach them.
dotenv.load()

from .. import cars  # noqa: E402
from .area import sweep  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser(prog="arpent.indexer", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--department", required=True,
                   help="INSEE code, e.g. 74. Comma-separated for a region, e.g. "
                        "54,55,57,88 — swept in order, each with its own checkpoint")
    p.add_argument("--kind", default="for_sale", choices=("for_sale", "for_rent", "car"))
    p.add_argument("--backend", default="auto",
                   help="auto (unlocker→proxy→browser, each tier only on a miss of "
                        "the one before; the default), proxy, unlocker, browser")
    p.add_argument("--concurrency", type=int, default=3,
                   help="parallel pages; above ~4 the residential pool blocks faster")
    p.add_argument("--pause", type=float, default=1.5, help="base delay between pages (s)")
    p.add_argument("--checkpoint", type=Path, default=None)
    p.add_argument("-v", "--verbose", action="store_true")
    a = p.parse_args()
    if cars.hidden(a.kind):
        p.error(cars.REFUSED)

    logging.basicConfig(
        level=logging.INFO if a.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    depts = [d.strip() for d in a.department.split(",") if d.strip()]
    if len(depts) > 1 and a.checkpoint:
        p.error("--checkpoint names one file; drop it when sweeping several "
                "departments — each one checkpoints under its own name")

    async def run_all() -> list[dict]:
        reports = []
        for d in depts:
            reports.append(await sweep(
                d, kind=a.kind, backend=a.backend, concurrency=a.concurrency,
                pause=a.pause, checkpoint=a.checkpoint,
            ))
            # A spend ceiling is global, so once one department hits it every
            # later one would only re-report the same wall. Stop and let the
            # checkpoints resume the rest tomorrow.
            if reports[-1]["stopped"]:
                break
        return reports

    reports = asyncio.run(run_all())
    # One department keeps the old single-object output; a region prints a list.
    print(json.dumps(reports[0] if len(depts) == 1 else reports,
                     indent=2, ensure_ascii=False))
    # Non-zero when a department is not fully covered — stopped early, or pages
    # no tier could fetch, or a price band too dense to paginate, or a
    # department the ceiling never let us start. Lets a systemd timer or a
    # shell loop tell "done" from "run me again".
    covered = len(reports) == len(depts) and all(r["complete"] for r in reports)
    return 0 if covered else 1


if __name__ == "__main__":
    sys.exit(main())
