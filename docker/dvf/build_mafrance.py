#!/usr/bin/env python3
"""Two rankings of mafrance.app per commune: safety and environment.

mafrance.app is an independent site that scores the communes; this keeps its
own view beside ours (`build_living.py`), never mixed into it: the two scores
are shown under its name, and Arpent's score does not read them.

One request to its public API covers the country (~0.5 MB). `fields` names the
two scores wanted, so the answer holds those and the INSEE code, nothing else:
the site also scores communes on immigration and religion, and a housing tool
must not steer anyone by the supposed origin or faith of the inhabitants. Do
not add them.

* `insecurite_score`      grows with recorded crime; the lower, the better.
* `degradation_env_score` grows with the damage to the environment, for the most
  part the land built over; the lower, the better.

Paris is there by arrondissement; Lyon and Marseille are only there whole.

    ref_mafrance(code_commune, safety, environment)
    ref_mafrance_meta(url, rows, built_at)

Too few communes, or an unreadable answer: the previous tables stay in place.

Run alone (the worker's `arpent-init` runs it every 6 months):

    python docker/dvf/build_mafrance.py .cache/dvf/dvf.duckdb

DuckDB refuses to write a file other processes have open: stop the site and
the MCP server first.

Env vars:
    MAFRANCE_API_URL      the communes' ranking of its API

Standalone on purpose (no `arpent` import): the DVF builder image holds this
directory and nothing else.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import duckdb

API_URL = os.getenv("MAFRANCE_API_URL", "https://mafrance.app/api/rankings/communes")
# Our column → the site's field.
SCORES = {"safety": "insecurite_score", "environment": "degradation_env_score"}
# France has ~35 000 communes: more than it holds, and fewer than a whole answer.
LIMIT = 40_000
MIN_ROWS = 30_000
RETRIES = 4

DDL = """
CREATE OR REPLACE TABLE ref_mafrance (
    code_commune VARCHAR, safety INTEGER, environment INTEGER
);
CREATE OR REPLACE TABLE ref_mafrance_meta (url VARCHAR, rows INTEGER, built_at TIMESTAMP);
"""


def request_url() -> str:
    return f"{API_URL}?limit={LIMIT}&fields={','.join(SCORES.values())}"


def fetch(url: str, *, retries: int = RETRIES, pause_s: float = 10.0,
          opener: Callable[..., Any] = urllib.request.urlopen,
          sleep: Callable[[float], None] = time.sleep) -> Any:
    """The decoded answer, or None after `retries` failures."""
    req = urllib.request.Request(
        url, headers={"User-Agent": "arpent-dvf-builder", "Accept": "application/json"})
    for attempt in range(1, retries + 1):
        try:
            # A constant https URL, or a mirror the operator configured.
            with opener(req, timeout=120) as r:  # nosec B310
                return json.loads(r.read())
        except Exception as e:  # noqa: BLE001 — network: report, retry, give up
            print(f"[mafrance] {type(e).__name__}: {e} (try {attempt}/{retries})", flush=True)
            if attempt < retries:
                sleep(pause_s * attempt)
    return None


def rows_of(answer: Any) -> list[tuple[str, int, int]]:
    """(INSEE code, safety, environment) of every commune scored on both."""
    data = answer.get("data") if isinstance(answer, dict) else None
    rows: dict[str, tuple[str, int, int]] = {}
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("COG") or "")
        scores = [item.get(field) for field in SCORES.values()]
        if len(code) == 5 and all(isinstance(s, (int, float)) for s in scores):
            rows[code] = (code, round(scores[0]), round(scores[1]))
    return list(rows.values())


def build(db_path: Path, *, fetch_json: Optional[Callable[[str], Any]] = None,
          min_rows: int = MIN_ROWS) -> int:
    """0 when the tables were written, 1 when the previous ones were kept."""
    url = request_url()
    rows = rows_of((fetch_json or fetch)(url))
    if len(rows) < min_rows:
        print(f"[mafrance] {len(rows):,} communes only — previous tables kept", flush=True)
        return 1
    con = duckdb.connect(str(db_path))
    try:
        con.execute("BEGIN TRANSACTION")
        con.execute(DDL)
        # Three lists rather than 35 000 single inserts.
        con.execute("INSERT INTO ref_mafrance SELECT unnest(?), unnest(?), unnest(?)",
                    [list(column) for column in zip(*rows, strict=True)])
        con.execute("INSERT INTO ref_mafrance_meta VALUES (?, ?, current_timestamp)",
                    [url, len(rows)])
        con.execute("COMMIT")
    finally:
        con.close()
    print(f"[mafrance] {len(rows):,} communes", flush=True)
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("db", nargs="?", default=".cache/dvf/dvf.duckdb", type=Path)
    args = ap.parse_args(argv)
    if not args.db.exists():
        print(f"no DVF database at {args.db} — run build_dvf.py first", file=sys.stderr)
        return 1
    return build(args.db)


if __name__ == "__main__":
    sys.exit(main())
