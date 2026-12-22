"""« Budget » of one ad — what it costs to finance, for its detail page.

The ad gives the price and whether it is a sale or a rental; the reader gives
the down payment, the duration and the rate. The arithmetic is
`tools.borrowing`, the one the assistant's `borrowing_capacity` and
`rent_capacity` use: this module only picks which way to run it.
"""
from __future__ import annotations

import math
from typing import Any, Optional

from .. import cars, scoring
from ..duck import query
from . import borrowing


def locate(listing_id: str) -> Optional[dict]:
    """The listing's kind and price, or None when it is not cached."""
    # equivalent mutant: SQL keywords and column names are case-insensitive
    rows = query("SELECT id, kind, price, title, description FROM lbc.listings WHERE id = ?"  # nosec B608 — fixed fragment
                 + cars.sql(), (listing_id,))
    return rows[0] if rows else None


def build(row: dict, down_payment: Optional[float],
          terms: borrowing.LoanTerms) -> Optional[dict[str, Any]]:
    """The payload for one row from `locate`; None when a budget says nothing
    about the ad (a car, or no price to start from)."""
    price = row.get("price")
    if not isinstance(price, (int, float)) or not math.isfinite(price) or price <= 0:
        return None
    if row.get("kind") == "for_sale":
        if scoring.sale_warning(row):
            return None
        return {"listing_id": row["id"], "kind": "purchase",
                "purchase": borrowing.purchase_budget(float(price), down_payment, terms)}
    if row.get("kind") == "for_rent":
        return {"listing_id": row["id"], "kind": "rent",
                "rent": borrowing.rent_budget(float(price))}
    return None
