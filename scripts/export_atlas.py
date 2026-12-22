#!/usr/bin/env python3
"""Export the listings cache to Parquet for Embedding Atlas.

Embedding Atlas (Apple, open source) is the analysis surface: it embeds the ad
bodies, projects them, auto-labels the clusters from their own keywords, and
gives full-text search, a paginated table and per-column histograms over
DuckDB-WASM. Reproducing that in-house would be a front-end project on its
own, so this script only prepares its input.

The interesting column is `sous_cotation` — the same ranking score the MCP
detector and the map use, recomputed here against the local DVF cohort. Colour
the atlas by it and the underpriced ads separate from the rest visually.

    python scripts/export_atlas.py             # → .cache/atlas/listings.parquet
    python scripts/export_atlas.py --kind car

Read-only: no scrape, no BrightData spend.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from arpent import cars  # noqa: E402
from arpent.web import data  # noqa: E402

# The whole planet: the cache holds mainland France plus the DOM (Réunion sits
# at lng 55), so a France-shaped box would silently drop rows.
WORLD = (-180.0, -90.0, 180.0, 90.0)

DEFAULT_OUT = Path(".cache/atlas/listings.parquet")


# Minimum body length worth embedding. Below this the "description" is really
# just the title repeated by the search page.
MIN_BODY = 80


def atlas_text(r: dict) -> str:
    """The text the atlas embeds and derives its cluster labels from.

    Only 24 of 2036 cached listings carry a real ad body (a search page returns
    a title, the body needs a detail fetch, and those cost BrightData credit).
    Embedding the body alone would therefore cluster almost everything into one
    blob labelled "Appartement-pièces". So the text is composed: title, type,
    size, commune, energy class, seller — the fields that actually separate one
    listing from another today — plus the body when there is one. The reference
    UI's own cluster labels mix commune names with property words, which is
    what this reproduces.
    """
    body = (r.get("description") or "").strip()
    parts = [
        r.get("title"),
        r.get("property_type"),
        f"{r['surface']:.0f} m²" if r.get("surface") else None,
        f"{r['rooms']} pièces" if r.get("rooms") else None,
        r.get("city"),
        f"dépt {(r.get('zipcode') or '')[:2]}" if r.get("zipcode") else None,
        f"DPE {r['dpe']}" if r.get("dpe") else None,
        r.get("seller_kind"),
        body if len(body) >= MIN_BODY else None,
    ]
    return " · ".join(str(p) for p in parts if p)


def rows(kind: Optional[str], limit: int) -> list[dict]:
    """Listings with their score, flattened to one row each.

    Column names follow the reference UI (`sous_cotation`, `surface_m2`,
    `price_per_m2`) so the atlas reads the same as his screenshots.
    """
    payload = data.listings(
        WORLD, kind, limit=limit, keep_description=True,
    )
    if payload["truncated"]:
        print(f"warning: stopped at the {limit}-row limit — pass a bigger "
              f"--limit to export everything", file=sys.stderr)
    now = time.time()
    out = []
    for r in payload["listings"]:
        market = r.get("market") or {}
        out.append({
            "id": r["id"],
            "title": r.get("title"),
            "texte": atlas_text(r),
            "description": r.get("description"),
            "price": r.get("price"),
            "surface_m2": r.get("surface"),
            "price_per_m2": r.get("price_per_sqm"),
            "rooms": r.get("rooms"),
            "bedrooms": r.get("bedrooms"),
            "property_type": r.get("property_type"),
            "dpe": r.get("dpe"),
            "ges": r.get("ges"),
            "seller_kind": r.get("seller_kind"),
            "city": r.get("city"),
            "zipcode": r.get("zipcode"),
            "departement": (r.get("zipcode") or "")[:2] or None,
            "insee_code": r.get("insee_code"),
            "site": r.get("site"),
            "kind": r.get("kind"),
            "url": r.get("url"),
            "lat": r.get("lat"),
            "lng": r.get("lng"),
            # Ranking model — see arpent/scoring.py.
            "sous_cotation": r.get("score"),
            "vs_marche_pct": r.get("decote_pct"),
            "robust_z": r.get("robust_z"),
            "confiance": r.get("confidence"),
            "comparabilite": r.get("comparability"),
            "dvf_median_m2": market.get("median_ppsqm"),
            "dvf_ventes": market.get("n_sales"),
            "dvf_rayon_m": market.get("radius_m"),
            "penalites": ", ".join(p["flag"] for p in (r.get("penalties") or [])) or None,
            "en_ligne_j": (
                int((now - r["first_seen_at"]) // 86400)
                if r.get("first_seen_at") else None
            ),
            "sous_cote": (r.get("score") or 0) > 0.5,
        })
    return out


def write_parquet(items: list[dict], out: Path) -> None:
    """JSON lines → Parquet through DuckDB.

    DuckDB is already a dependency and reads JSON natively, so this needs
    neither pandas nor pyarrow of its own.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                     encoding="utf-8") as fh:
        for item in items:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
        tmp = Path(fh.name)
    try:
        import duckdb

        # Relational API rather than `COPY … TO ?`: COPY's target is not a
        # parameter slot, and mixing one bound placeholder with one literal
        # made DuckDB read the output path as the input glob.
        duckdb.read_json(str(tmp), format="newline_delimited").write_parquet(str(out))
    finally:
        tmp.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--kind", default="for_sale",
                    help="listing kind, or 'all' (default: for_sale)")
    ap.add_argument("--limit", type=int, default=200_000)
    ap.add_argument("-o", "--out", type=Path, default=DEFAULT_OUT)
    args = ap.parse_args()

    if cars.hidden(args.kind):
        ap.error(cars.REFUSED)
    items = rows(None if args.kind == "all" else args.kind, args.limit)
    if not items:
        print(f"no listings of kind={args.kind} in the cache", file=sys.stderr)
        return 1
    write_parquet(items, args.out)
    scored = sum(1 for i in items if i["sous_cotation"] is not None)
    under = sum(1 for i in items if i["sous_cote"])
    print(f"{len(items):,} listings → {args.out} "
          f"({args.out.stat().st_size / 1024:.0f} KiB)")
    print(f"scored against local DVF: {scored:,} · sous-cotées: {under:,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
