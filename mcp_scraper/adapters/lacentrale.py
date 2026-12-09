"""La Centrale (and Argus fallback) — external car price reference.

Used by `detect_underpriced_cars(..., enrich=True)` to cross-check the
self-cohort median from leboncoin against an independent source.

Strategy:
  1. Primary: search lacentrale.fr listings for the same (brand, model,
     year ±2, mileage ±30%, fuel) and take the median asking price.
     This is still asking-price, but on a different marketplace with a
     pro-heavy seller mix → useful sanity check.
  2. Fallback: argus.fr cote URL (best-effort HTML scrape).

Both paths go through the existing Web Unlocker (BRD_TOKEN) — same
DataDome story as leboncoin, no extra plumbing.
"""
from __future__ import annotations

import json
import logging
import re
import statistics
from typing import Optional
from urllib.parse import quote, urlencode

from .. import brd

_log = logging.getLogger(__name__)


_LACENTRALE_BASE = "https://www.lacentrale.fr"
_ARGUS_BASE = "https://www.largus.fr"

# JSON-LD blocks lacentrale embeds for each listing card.
_LD_RE = re.compile(
    r'<script type="application/ld\+json">(.+?)</script>',
    re.DOTALL,
)
# Fallback price regex: lacentrale renders "12 990 €" in the SERP.
_PRICE_RE = re.compile(r'(\d{1,3}(?:[  ]\d{3})+|\d{4,6})\s*€')

# Fuel → lacentrale URL enum (energy=ess|dies|elec|hyb|gpl).
_LC_FUEL: dict[str, str] = {
    "essence":    "ess",
    "diesel":     "dies",
    "electrique": "elec",
    "électrique": "elec",
    "hybride":    "hyb",
    "gpl":        "gpl",
}
_LC_GEARBOX: dict[str, str] = {
    "manuelle":     "MANUAL",
    "manuel":       "MANUAL",
    "automatique":  "AUTO",
    "auto":         "AUTO",
}


def _parse_int(s: str) -> Optional[int]:
    digits = "".join(c for c in s if c.isdigit())
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def _prices_from_jsonld(html: str) -> list[int]:
    """Pull asking prices from JSON-LD Offer/Product blocks."""
    prices: list[int] = []
    for m in _LD_RE.finditer(html):
        try:
            data = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        nodes = data if isinstance(data, list) else [data]
        for node in nodes:
            if not isinstance(node, dict):
                continue
            offer = node.get("offers")
            if isinstance(offer, dict):
                p = offer.get("price")
                if isinstance(p, (int, float)) and 500 < p < 500_000:
                    prices.append(int(p))
                elif isinstance(p, str):
                    n = _parse_int(p)
                    if n and 500 < n < 500_000:
                        prices.append(n)
    return prices


def _prices_from_text(html: str) -> list[int]:
    """Last-resort price harvest from the rendered SERP body."""
    out: list[int] = []
    for raw in _PRICE_RE.findall(html):
        n = _parse_int(raw)
        if n and 500 < n < 500_000:
            out.append(n)
    return out


def _build_lacentrale_url(
    brand: str,
    model: str,
    year_min: Optional[int],
    year_max: Optional[int],
    mileage_min: Optional[int],
    mileage_max: Optional[int],
    fuel: Optional[str],
    gearbox: Optional[str],
) -> str:
    brand_up = brand.upper().strip().replace(" ", "%20")
    model_up = model.upper().strip().replace(" ", "%20") if model else ""
    mmc = f"{brand_up}:{model_up}" if model_up else brand_up

    params: dict[str, str] = {"makesModelsCommercialNames": mmc}
    if year_min:    params["yearMin"] = str(year_min)
    if year_max:    params["yearMax"] = str(year_max)
    if mileage_min: params["mileageMin"] = str(mileage_min)
    if mileage_max: params["mileageMax"] = str(mileage_max)
    if fuel:
        code = _LC_FUEL.get(fuel.lower())
        if code:
            params["energy"] = code
    if gearbox:
        code = _LC_GEARBOX.get(gearbox.lower())
        if code:
            params["gearbox"] = code
    return f"{_LACENTRALE_BASE}/listing?{urlencode(params, safe=':%')}"


class LaCentraleAdapter:
    """Price reference for cars. Public method: `reference_price`."""

    id = "lacentrale"
    description = "lacentrale.fr listing median — external price reference for cars"

    async def reference_price(
        self,
        brand: str,
        model: str,
        year: int,
        mileage_km: int,
        fuel: Optional[str] = None,
        gearbox: Optional[str] = None,
        year_window: int = 2,
        mileage_window_pct: float = 0.30,
    ) -> Optional[dict]:
        """Return {price (median), source, kind, sample_size, low, high, url} or None.

        Builds a cohort on lacentrale.fr matching (brand, model, year±window,
        mileage±window_pct, fuel, gearbox) and returns the median asking
        price. Falls back to argus.fr cote on lacentrale failure.

        `kind` says what the price is: "asking_price" for the median of lacentrale
        ads, "cote" for the argus price guide. They are not the same measure, and
        hedonic.anchor_bias treats their gaps differently.
        """
        # Primary: lacentrale listings.
        try:
            url = _build_lacentrale_url(
                brand=brand,
                model=model,
                year_min=year - year_window,
                year_max=year + year_window,
                mileage_min=int(mileage_km * (1 - mileage_window_pct)),
                mileage_max=int(mileage_km * (1 + mileage_window_pct)),
                fuel=fuel,
                gearbox=gearbox,
            )
            html = await brd.fetch_html(url)
            prices = _prices_from_jsonld(html) or _prices_from_text(html)
            # Strip obvious outliers (vendor totals, addresses misread as prices).
            prices = [p for p in prices if 1000 <= p <= 200_000]
            if len(prices) >= 5:
                prices.sort()
                return {
                    "price": int(statistics.median(prices)),
                    "source": "lacentrale",
                    "kind": "asking_price",
                    "sample_size": len(prices),
                    "low": prices[len(prices) // 10] if len(prices) >= 10 else prices[0],
                    "high": prices[-len(prices) // 10] if len(prices) >= 10 else prices[-1],
                    "url": url,
                }
            _log.info("lacentrale: too few prices (%d) for %s %s %d", len(prices), brand, model, year)
        except Exception as e:
            _log.warning("lacentrale fetch failed: %s — falling back to argus", e)

        # Fallback: argus.fr cote page (best-effort).
        try:
            return await self._argus_cote(brand, model, year, fuel)
        except Exception as e:
            _log.warning("argus cote failed: %s", e)
            return None

    async def _argus_cote(
        self,
        brand: str,
        model: str,
        year: int,
        fuel: Optional[str],
    ) -> Optional[dict]:
        """Argus cote scrape — last-resort reference.

        argus.fr publishes "cote" pages by brand/model/year. The page
        embeds a single private-sale price in the markup; we extract the
        first €-amount inside the main content block.
        """
        slug_brand = brand.lower().replace(" ", "-")
        slug_model = model.lower().replace(" ", "-") if model else ""
        path = f"/cote-automobile/{quote(slug_brand)}/{quote(slug_model)}/{year}/"
        url = f"{_ARGUS_BASE}{path}"
        html = await brd.fetch_html(url)
        prices = _prices_from_text(html)
        prices = [p for p in prices if 1000 <= p <= 200_000]
        if not prices:
            return None
        # Argus pages list a few prices (good/average/bad condition);
        # the median is the "average" estimate.
        prices.sort()
        return {
            "price": int(statistics.median(prices)),
            "source": "argus",
            "kind": "cote",
            "sample_size": len(prices),
            "low": prices[0],
            "high": prices[-1],
            "url": url,
        }
