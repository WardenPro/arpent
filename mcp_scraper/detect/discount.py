"""The seller's price posture, shaped for a tool response.

One module because both detectors report it and they had already drifted apart
once: the immo path compared `initial_price > price` while the car path did the
same test on a different variable, so a re-listing upwards was silently a
"no drop" in one and absent in the other.
"""
from __future__ import annotations

from typing import Optional

# A cut older than this reads as a price the seller has already given up on
# moving: the concession was made and it still has not sold, so the next one is
# the one to negotiate. Under it, the seller is actively repricing.
FRESH_CUT_DAYS = 45
# Above this, we simply were not looking when the price moved, so the cut date
# is our sampling gap rather than a fact. Callers should present it as a range.
VAGUE_BRACKET_DAYS = 14
# A drop this deep is far more often a change of what the price *means* than a
# concession. Ad 3202448152 went 169 990 → 52 990 (-69 %) by being re-listed as
# a vente à terme, where the figure shown is the bouquet; scoring now penalises
# that wording, but a re-list as "prix hors honoraires", or a plain typo, lands
# the same way with no wording to catch. So the number is still reported — it is
# real — and marked as needing a look before anyone acts on it.
IMPLAUSIBLE_DROP_PCT = 35.0


def seller_discount(d: Optional[dict]) -> dict:
    """Shape `store.decote()` output for a tool response.

    `history_note` exists so a consumer cannot mistake a wide observation
    bracket for a precise cut date — the number is only as good as our sweep
    cadence, and saying so is cheaper than being quietly wrong.
    """
    if not d:
        return {"price_drop_pct_since_post": None, "seller_discount": None}
    total = d.get("total_pct")
    last_age = d.get("days_since_last_cut")
    bracket = d.get("last_cut_bracket_days")
    if d["n_cuts"] == 0 and d["n_raises"] == 0:
        posture = "prix jamais modifié"
    elif d["n_raises"] and not d["n_cuts"]:
        posture = "prix relevé"
    elif last_age is not None and last_age <= FRESH_CUT_DAYS:
        posture = "baisse récente"
    else:
        posture = "baisse ancienne, prix figé depuis"
    suspect = (total or 0) >= IMPLAUSIBLE_DROP_PCT
    if suspect:
        posture = "baisse invraisemblable — vérifier la base de prix"
    return {
        # Kept under its original name: existing clients read this key.
        "price_drop_pct_since_post": total if (total or 0) > 0 else None,
        "seller_discount": {
            "total_pct": total,
            "total_abs": d.get("total_abs"),
            "initial_price": d.get("initial_price"),
            "n_cuts": d["n_cuts"],
            "n_raises": d["n_raises"],
            "last_cut_pct": d.get("last_cut_pct"),
            "days_since_last_cut": last_age,
            "days_at_current_price": d.get("stalled_days"),
            "days_on_market": d.get("days_on_market"),
            "pct_per_month": d.get("pct_per_month"),
            "posture": posture,
            # True means "do not act on total_pct without reading the ad": the
            # two prices are probably not the same kind of price.
            "needs_check": suspect,
            "history_note": (
                "date de baisse encadrée à ±%.0f j (fréquence de nos passages)"
                % bracket
                if bracket is not None and bracket > VAGUE_BRACKET_DAYS else None),
        },
    }


def days_on_market(discount: dict) -> Optional[int]:
    """`first_seen_days_ago` from a `seller_discount()` payload."""
    dom = (discount["seller_discount"] or {}).get("days_on_market")
    return int(dom) if dom is not None else None
