"""Neutral search filter schema + helpers.

The MCP `search` tool accepts a flat dict of filters with *semantic*
keys (e.g. `min_bedrooms`, `dpe`, `near`). Each adapter is responsible
for translating that dict into its own URL params / API body, AND for
post-fetch filtering for criteria the upstream API doesn't expose.

Why a normalized schema:
- One mental model across leboncoin / vinted / ebay
- The LLM picks intent ("appart 3p Lyon <250k") and the adapters do the
  busy work of mapping to whatever raw codes each site uses
"""
from __future__ import annotations

import math
import re
from typing import Annotated, Optional

from pydantic import AfterValidator, BaseModel, Field

from .geo import haversine_m
from .schemas import Listing
from .text import fold


def _finite_or_none(bound: Optional[float]) -> Optional[float]:
    """No bound for inf, -inf and NaN, which pydantic reads from "inf", "nan" or "1e400".

    Not a finite number, so not a constraint: a URL builder would raise on `int(inf)`, and
    no listing passes a NaN bound."""
    return bound if bound is None or math.isfinite(bound) else None


# A float range bound: None, i.e. no constraint, unless it is a finite number.
FloatBound = Annotated[Optional[float], AfterValidator(_finite_or_none)]


class NearFilter(BaseModel):
    lat: float
    lng: float
    radius_m: int = Field(..., gt=0)
    # Optional human-readable label for the point (e.g. "Thonon-les-Bains").
    # Used to build leboncoin's native radius `locations` token, which has
    # the form "<label>__<lat>_<lng>_<radius_m>". The label is cosmetic on
    # leboncoin's side — the geo filter is driven by lat/lng/radius — but a
    # real city name keeps the generated URL readable.
    label: Optional[str] = None


class SearchFilters(BaseModel):
    """Neutral filter object accepted by every adapter.

    None / unset = no constraint. Adapters apply what they can via the
    upstream API and fall back to post-fetch filtering for the rest.
    """
    # Listing kind
    kind: Optional[str] = None          # "for_sale" | "for_rent" | "car"
    property_type: Optional[str] = None  # "house" | "apartment" | "land" | "parking" | ...

    # Numeric ranges
    price_min: FloatBound = None
    price_max: FloatBound = None
    surface_min: FloatBound = None   # m²
    surface_max: FloatBound = None
    rooms_min: Optional[int] = None
    rooms_max: Optional[int] = None
    bedrooms_min: Optional[int] = None
    bedrooms_max: Optional[int] = None

    # Vehicle (kind="car") — None / unset = no constraint
    brand: Optional[str] = None
    model: Optional[str] = None
    mileage_min: Optional[int] = None   # km
    mileage_max: Optional[int] = None
    year_min: Optional[int] = None      # registration year
    year_max: Optional[int] = None
    fuel: Optional[str] = None          # "essence" | "diesel" | "electrique" | "hybride" | "gpl"
    gearbox: Optional[str] = None       # "manuelle" | "automatique"
    vehicle_type: Optional[str] = None  # "berline" | "suv" | "citadine" | "break" | "monospace" | "coupe" | "cabriolet" | "4x4" | "utilitaire"

    # Energy
    dpe: Optional[list[str]] = None   # e.g. ["A", "B"]
    ges: Optional[list[str]] = None

    # Boolean features (any of: garden, balcony, terrace, elevator, parking, pool, cellar)
    features: Optional[list[str]] = None

    # Location: free text and/or geo radius
    city: Optional[str] = None
    zipcode: Optional[str] = None
    # French INSEE department number (e.g. "74" for Haute-Savoie,
    # "2A"/"2B" for Corsica). Maps to leboncoin's `d_<code>` location
    # token. Useful for "all listings in a department" searches.
    department: Optional[str] = None
    near: Optional[NearFilter] = None

    # Seller type
    seller_kind: Optional[str] = None   # "private" | "pro"

    model_config = {"extra": "allow"}


# ---------- post-fetch filter helpers ----------

# Attribute label substrings (lowercased) used to detect a feature on a Listing.
# leboncoin uses French labels; tolerate variations.
FEATURE_HINTS: dict[str, tuple[str, ...]] = {
    "garden":   ("jardin", "garden"),
    "balcony":  ("balcon",),
    "terrace":  ("terrasse",),
    "elevator": ("ascenseur",),
    "parking":  ("parking", "garage", "place de stationnement"),
    "pool":     ("piscine",),
    "cellar":   ("cave",),
}


def _attrs_text(listing: Listing) -> str:
    """Concatenated attribute text for substring matching."""
    parts = [(k or "") + " " + (v or "") for k, v in (listing.attributes or {}).items()]
    return (listing.description or "") + " " + " ".join(parts)


# French numbers separate thousands with a space (regular, NBSP or narrow
# NBSP): "120 000 km" is 120000, not 120. Drop the separator before parsing,
# but only between a digit and a full 3-digit group, so "4 pièces 2 salles"
# still reads 4 and "950 km" still reads 950.
_THOUSANDS_SEP_RE = re.compile(r"(?<=\d)\s(?=\d{3}\b)")
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?")


def _extract_number(listing: Listing, *labels: str) -> Optional[float]:
    """Pull the first numeric value from attributes whose label contains
    any of `labels` (case-insensitive). Strips units like 'm²', '€' and
    French thousands separators ("120 000 km" → 120000.0)."""
    for k, v in (listing.attributes or {}).items():
        kl = k.lower()
        if any(label in kl for label in labels):
            m = _NUMBER_RE.search(_THOUSANDS_SEP_RE.sub("", v or ""))
            if m:
                try:
                    return float(m.group().replace(",", "."))
                except ValueError:
                    continue
    return None


def listing_surface(l: Listing) -> Optional[float]:
    return _extract_number(l, "surface")


def listing_rooms(l: Listing) -> Optional[int]:
    n = _extract_number(l, "nombre de pièces", "pièces", "rooms")
    return int(n) if n is not None else None


def listing_bedrooms(l: Listing) -> Optional[int]:
    n = _extract_number(l, "chambre", "bedroom")
    return int(n) if n is not None else None


def listing_dpe(l: Listing) -> Optional[str]:
    for k, v in (l.attributes or {}).items():
        if "classe énergie" in k.lower() or k.lower() == "dpe" or "energie" in k.lower():
            v = v.strip().upper()
            if v and v[0] in "ABCDEFG":
                return v[0]
    return None


def listing_ges(l: Listing) -> Optional[str]:
    for k, v in (l.attributes or {}).items():
        if k.upper() == "GES" or ("gaz" in k.lower() and "effet" in k.lower()):
            v = v.strip().upper()
            if v and v[0] in "ABCDEFG":
                return v[0]
    return None


def listing_mileage(l: Listing) -> Optional[int]:
    n = _extract_number(l, "kilométrage", "kilometrage", "mileage")
    return int(n) if n is not None else None


def listing_year(l: Listing) -> Optional[int]:
    n = _extract_number(l, "année-modèle", "année", "annee", "year")
    return int(n) if n is not None else None


def _attr_value(l: Listing, *labels: str) -> Optional[str]:
    """Return first attribute value whose label (case-insensitive) contains any of `labels`."""
    for k, v in (l.attributes or {}).items():
        kl = k.lower()
        if any(label in kl for label in labels):
            s = (v or "").strip()
            if s:
                return s
    return None


def listing_brand(l: Listing) -> Optional[str]:
    return _attr_value(l, "marque", "brand")


def listing_model(l: Listing) -> Optional[str]:
    return _attr_value(l, "modèle", "modele", "model")


def listing_fuel(l: Listing) -> Optional[str]:
    # leboncoin labels this attribute "Énergie", not "Carburant" — matching
    # only the latter left every car in the cache with fuel NULL, so the
    # `fuel` cohort filter never matched anything.
    v = _attr_value(l, "carburant", "énergie", "energie", "fuel")
    return v.lower() if v else None


def listing_gearbox(l: Listing) -> Optional[str]:
    v = _attr_value(l, "boîte de vitesse", "boite de vitesse", "transmission", "gearbox")
    return v.lower() if v else None


def listing_vehicle_type(l: Listing) -> Optional[str]:
    v = _attr_value(l, "type de véhicule", "type de vehicule", "vehicle type")
    return v.lower() if v else None


def listing_has_feature(l: Listing, feature: str) -> bool:
    hints = FEATURE_HINTS.get(feature, (feature,))
    text = _attrs_text(l).lower()
    return any(h in text for h in hints)


# Substrings (lowercased) used to map LBC category labels back to our
# neutral property_type values. Needed because we no longer pass
# real_estate_type in the URL (triggers DataDome captcha).
_PROPERTY_TYPE_HINTS: dict[str, tuple[str, ...]] = {
    "apartment": ("appartement",),
    "house":     ("maison",),
    "land":      ("terrain",),
    "parking":   ("parking", "stationnement", "garage"),
    "other":     ("autre",),
}


# An income-property building has no type of its own on leboncoin — its
# `real_estate_type` enum stops at 5=Autre — so the only place it announces
# itself is the title. Measured on 177 for-sale titles carrying the word:
# 154 were filed as "other", 5 as "house", 2 as "apartment", i.e. invisible
# either way.
_IMMEUBLE_RE = re.compile(r"immeuble|de\s+rapport", re.I)
# The words that describe the *object* when they come first. "Maison 163 m² +
# commerce dans immeuble de ville" is a house; "Annecy – Immeuble de rapport
# rénové – 3 appartements" is a building even though "appartements" follows.
# Position is the discriminator, not presence.
_OTHER_KIND_RE = re.compile(
    r"\b(maisons?|appartements?|studios?|terrains?|parkings?|garages?|villas?|chalets?)\b",
    re.I)
# "dans immeuble" says where the thing is, not what it is — and word order
# alone does not catch it: "T1 Bis rénové dans immeuble sécurisé" names no
# other kind of property, so nothing precedes the word to outrank it.
_IN_A_BUILDING_RE = re.compile(
    r"(?:dans|au\s+sein\s+d[eu']|d'un|de\s+l')\s+$", re.I)


def _titled_immeuble(title: Optional[str]) -> bool:
    """True when the title presents the ad as a building, not as a lot in one."""
    if not title:
        return False
    m = _IMMEUBLE_RE.search(title)
    if not m:
        return False
    if _IN_A_BUILDING_RE.search(title[max(0, m.start() - 14):m.start()]):
        return False
    other = _OTHER_KIND_RE.search(title)
    return other is None or m.start() < other.start()


def listing_property_type(l: Listing) -> Optional[str]:
    """Infer neutral property_type ('apartment','house','land','parking',
    'immeuble','other') from the listing's attrs, with the title as the only
    source for 'immeuble'."""
    # Title first, and deliberately ahead of the attributes: the site files
    # these under "Autre", so trusting the attribute would keep every building
    # in the same bucket as the parking boxes and the atypical lots.
    if _titled_immeuble(l.title):
        return "immeuble"
    for k, v in (l.attributes or {}).items():
        if "type de bien" in k.lower() or k.lower() == "type":
            vl = (v or "").lower()
            for pt, hints in _PROPERTY_TYPE_HINTS.items():
                if any(h in vl for h in hints):
                    return pt
    cat = (l.category or "").lower()
    for pt, hints in _PROPERTY_TYPE_HINTS.items():
        if any(h in cat for h in hints):
            return pt
    return None


def _listing_matches_property_type(l: Listing, pt: str) -> bool:
    hints = _PROPERTY_TYPE_HINTS.get(pt)
    if not hints:
        return True  # unknown type → don't filter
    cat = (l.category or "").lower()
    if any(h in cat for h in hints):
        return True
    # Fallback: check the "Type de bien" attribute that LBC sets on
    # real-estate ads when the category itself is generic.
    for k, v in (l.attributes or {}).items():
        if "type de bien" in k.lower() or k.lower() == "type":
            if any(h in v.lower() for h in hints):
                return True
    return False


def matches(l: Listing, f: SearchFilters) -> bool:
    """Apply post-fetch filtering. Each None field skips its check."""
    if f.property_type and not _listing_matches_property_type(l, f.property_type):
        return False

    if f.price_min is not None and (not l.price or l.price.amount is None or l.price.amount < f.price_min):
        return False
    if f.price_max is not None and (not l.price or l.price.amount is None or l.price.amount > f.price_max):
        return False

    if f.surface_min is not None:
        s = listing_surface(l)
        if s is None or s < f.surface_min:
            return False
    if f.surface_max is not None:
        s = listing_surface(l)
        if s is None or s > f.surface_max:
            return False

    if f.rooms_min is not None:
        r = listing_rooms(l)
        if r is None or r < f.rooms_min:
            return False
    if f.rooms_max is not None:
        r = listing_rooms(l)
        if r is None or r > f.rooms_max:
            return False

    if f.bedrooms_min is not None:
        b = listing_bedrooms(l)
        if b is None or b < f.bedrooms_min:
            return False
    if f.bedrooms_max is not None:
        b = listing_bedrooms(l)
        if b is None or b > f.bedrooms_max:
            return False

    if f.dpe:
        d = listing_dpe(l)
        if d is None or d not in {x.upper() for x in f.dpe}:
            return False
    if f.ges:
        g = listing_ges(l)
        if g is None or g not in {x.upper() for x in f.ges}:
            return False

    if f.features:
        for feat in f.features:
            if not listing_has_feature(l, feat):
                return False

    # Vehicle labels are compared through `fold` (lowercase + accents
    # stripped): leboncoin writes "Citroën" and "Électrique", callers type
    # "Citroen" and "electrique". A raw comparison matched neither, so a
    # brand or fuel spelled without its accents returned an empty search
    # while the URL had asked leboncoin for exactly the right cars.
    if f.brand:
        brand = listing_brand(l)
        if not brand or fold(f.brand) not in fold(brand):
            return False
    if f.model:
        m = listing_model(l)
        if not m or fold(f.model) not in fold(m):
            return False
    if f.mileage_min is not None or f.mileage_max is not None:
        km = listing_mileage(l)
        if km is None:
            return False
        if f.mileage_min is not None and km < f.mileage_min:
            return False
        if f.mileage_max is not None and km > f.mileage_max:
            return False
    if f.year_min is not None or f.year_max is not None:
        y = listing_year(l)
        if y is None:
            return False
        if f.year_min is not None and y < f.year_min:
            return False
        if f.year_max is not None and y > f.year_max:
            return False
    if f.fuel:
        fl = listing_fuel(l)
        if not fl or fold(f.fuel) not in fold(fl):
            return False
    if f.gearbox:
        g = listing_gearbox(l)
        # "manu" matches "manuelle", "auto" matches "automatique"
        if not g or fold(f.gearbox)[:4] not in fold(g):
            return False
    if f.vehicle_type:
        vt = listing_vehicle_type(l)
        if not vt or fold(f.vehicle_type) not in fold(vt):
            return False

    if f.seller_kind and l.seller and l.seller.kind:
        if l.seller.kind.lower() != f.seller_kind.lower():
            return False

    if f.near and l.location and l.location.lat is not None and l.location.lng is not None:
        dist = haversine_m(f.near.lat, f.near.lng, l.location.lat, l.location.lng)
        if dist > f.near.radius_m:
            return False

    return True
