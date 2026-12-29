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
import unicodedata
from collections.abc import Callable
from typing import Annotated, Optional

from pydantic import AfterValidator, BaseModel, Field

from .geo import haversine_m
from .hedonic import car_fold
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

    # Rental state: True = furnished, False = unfurnished, None = no constraint.
    # An ad that does not say is dropped by either value: unknown is not
    # unfurnished. No adapter sends it upstream; `matches` applies it.
    furnished: Optional[bool] = None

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


def listing_price(l: Listing) -> Optional[float]:
    return l.price.amount if l.price else None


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


# ---------- furnished / unfurnished ----------

# In the normal form below, `meublx` is "meublé" written with its accent. Folding
# it away would merge the adjective with the noun: "loué meublé" and "meuble TV".
_M = r"(?:meublxe?s?|meublees?|meubles?)"
# Without the accent, only the feminine is surely the adjective. "MEUBLE" is
# read as one in a title, or right after the word for what is let, never as in
# "un meuble vasque".
_HOME = (r"(?:appartements?|apparts?|appt?|studios?|studettes?|[tf]\s?\d(?: ?bis)?|pieces?|chambres?|"
         r"maisons?|villas?|logements?|duplex|lofts?|colocations?|residences?|biens?|m2)")
_RENTED = r"(?:locations?|louer?|loues?|louees?|bail|baux)"
_FULLY = r"(?:(?:entierement|completement|totalement|tout|toute|bien|est|sont) )*"
_BARE_NOUN = (r"(?<!\bun )(?<!\ble )(?<!\bles )(?<!\bdes )(?<!\bdu )(?<!\bde )(?<!\bce )(?<!\bavec )"
              r"\bmeubles?\b(?! (?:tv|tele\w*|vasques?|de|du|sous|hauts?|bas|eviers?|sur|lavabos?|a|en)\b)")

# Phrases that hold the word and say nothing of the home itself.
_NOT_THE_HOME = re.compile("|".join((
    r"\bmeublx?e?s? (?:de|du) tourisme",
    r"\b(?:loueur|loueurs|activite|statut|regime|fiscalite)(?: \w+){0,3} (?:en |de )?" + _M + r"\b",
    # "cuisine équipée et meublée": one room, and only in the feminine, so that
    # "studio avec cuisine équipée meublé" still speaks of the studio.
    r"\b(?:cuisines?|kitchenettes?|salles? de bains?|salles? d eau|sdb|sde|terrasses?|entrees?|"
    r"buanderies?|verandas?)(?:[ ,]+(?:est|et|toute|bien|entierement|totalement|completement|semi|"
    r"americaine|amenagees?|equipees?|ouvertes?|fermees?|separees?|independantes?|integrees?|"
    r"modernes?|neuves?|recentes?|fonctionnelles?))*[ ,]+(?:meublxes?|meublees?)\b",
    r"\b(?:sejour|salon|dressing|placard|balcon)s? (?:" + _FULLY + r")meublxs?\b",
)))
_MAYBE = (r"(?:possibilites?|possibles?|possiblement|eventuel\w*|options?|choix|demande|souhait\w*|"
          r"besoin|envisageable|peut|peuvent|pourra|pouvant|potentiel\w*|semi|partiellement|"
          r"partielle?|partie|si)")
_AMBIGUOUS = re.compile("|".join((
    # "meublé ou non", "vide ou meublé", "meublé / non meublé"
    _M + r" ?(?:ou|/|et/ou) ?(?:non|pas|vides?|nue?s?)\b",
    _M + r" et (?:non " + _M + r"|vides?|nue?s?)\b",
    r"\b(?:vides?|nue?s?|non " + _M + r"|non) ?(?:ou|et|/|et/ou) ?(?:en )?" + _M + r"\b",
    # "possibilité meublé", "peut être loué meublé", "semi-meublé", "meublé sur demande"
    r"\b" + _MAYBE + r"(?: [\w/]+){0,4}? " + _M + r"\b",
    r"\b" + _M + r"(?: [\w/]+){0,2}? " + _MAYBE + r"\b",
)))
_UNFURNISHED = re.compile("|".join((
    r"\b(?:non|pas|ni)(?: (?:loue|louee|est|entierement))? " + _M + r"\b",
    _M + r" ?: ?non\b",
    r"\b(?:loue|loues|louee|louees) (?:vides?|nue?s?)\b(?! de\b)",
)))
# Said of a let. In a sale ad they are a project or a vacancy ("idéal location
# nue", "appartement vide"), not the state of the home.
_LET_UNFURNISHED = re.compile("|".join((
    r"\bsans (?:aucun )?meubles?\b",
    r"\b(?:" + _RENTED + r"|" + _HOME + r") (?:vides?|nue?s?)\b"
    r"(?! (?:de|des|du|d|sur|sanitaires?|ordures?|greniers?|a partir|a compter|depuis)\b)",
)))
_LET_FURNISHED = re.compile(r"\blocations? (?:en )?" + _M + r"\b")
_FURNISHED = re.compile(r"\b(?:meublxe?s?|meublees?)\b|\b(?:" + _HOME + "|" + _RENTED + ") "
                        + _FULLY + _BARE_NOUN)
_FURNISHED_TITLE = re.compile(_FURNISHED.pattern + "|" + _BARE_NOUN)


def _furnishing_text(text: Optional[str]) -> str:
    # equivalent mutant: `fold` lowercases below, and a placeholder word says nothing of the state
    s = re.sub(r"\bmeubl[éèê]", "meublx", unicodedata.normalize("NFC", text or "").lower())
    s = re.sub(r"\(e\)", "", re.sub(r"[-‐‑–'’_]", " ", s))
    # A line is a clause of its own: `fold` would glue it to the next one.
    return " . ".join(fold(line) for line in s.splitlines())


def furnished_from_text(title: Optional[str], description: Optional[str],
                        *, for_sale: bool = False) -> Optional[bool]:
    """Whether the ad's own words say the home is furnished; None when they do
    not, or say two things.

    `for_sale`: such an ad speaks of the letting it hopes for ("parfait pour une
    location meublée"), which is not the state of the home it sells.
    """
    said: set[bool] = set()
    for raw, furnished in ((title, _FURNISHED_TITLE), (description, _FURNISHED)):
        text = _furnishing_text(raw)
        # equivalent mutant: the full stop is what cuts the clause, whatever unknown word stands by it
        text = _NOT_THE_HOME.sub(" . ", text)
        if for_sale:
            # equivalent mutant: the full stop is what cuts the clause, whatever unknown word stands by it
            text = _LET_FURNISHED.sub(" . ", text)
        if _AMBIGUOUS.search(text):
            return None
        negatives = (_UNFURNISHED,) if for_sale else (_UNFURNISHED, _LET_UNFURNISHED)
        for pattern in negatives:
            # equivalent mutant: the full stop is what cuts the clause, whatever unknown word stands by it
            text, n = pattern.subn(" . ", text)
            if n:
                said.add(False)
        if furnished.search(text):
            said.add(True)
    return said.pop() if len(said) == 1 else None


# leboncoin's `furnished` attribute reads "Ce bien est" / "Meublé"; no recorded
# page here holds one, so its raw key and codes (1, 2) are read too.
_FURNISHED_LABEL_RE = re.compile(r"\b(?:ce bien est|(?:non )?meublee?|furnished)\b")
_FURNISHED_VALUES = {
    **dict.fromkeys(("meuble", "meublee", "oui", "1", "true", "furnished"), True),
    **dict.fromkeys(("non meuble", "non meublee", "vide", "nu", "non", "0", "2", "false",
                     "unfurnished"), False),
}


def site_furnished(l: Listing) -> Optional[bool]:
    """What the site's own field says, None without one that can be read."""
    for k, v in (l.attributes or {}).items():
        if _FURNISHED_LABEL_RE.search(fold(k)):
            # equivalent mutant: a placeholder is no known value, as an empty one
            value = _FURNISHED_VALUES.get(fold((v or "").replace("-", " ")))
            if value is not None:
                return value
    return None


def listing_furnished(l: Listing) -> Optional[bool]:
    """True = furnished, False = unfurnished, None = the ad does not say.

    The site's own field first, the ad's words otherwise."""
    said = site_furnished(l)
    if said is not None:
        return said
    # equivalent mutant: a placeholder names no sale, as an empty text
    where = fold(f"{l.category or ''} {l.url or ''}")
    return furnished_from_text(l.title, l.description, for_sale="vente" in where or "achat" in where)


def _matches_range(
    listing: Listing, read: Callable[[Listing], float | None],
    minimum: float | None, maximum: float | None,
) -> bool:
    if minimum is None and maximum is None:
        return True
    value = read(listing)
    if value is None:
        return False
    if minimum is not None and value < minimum:
        return False
    if maximum is not None and value > maximum:
        return False
    return True


def gearbox_asked(value: str) -> str:
    """What a gearbox filter looks for in an ad's folded label: its first four
    letters, so that « manu » and « manual » match « manuelle », « auto » and
    « automatic » match « automatique ». The one rule of the search, of the ads
    it answers from the store and of the site."""
    return fold(value)[:4]


def matches(l: Listing, f: SearchFilters) -> bool:
    """Apply post-fetch filtering. Each None field skips its check."""
    if f.property_type and not _listing_matches_property_type(l, f.property_type):
        return False

    if not _matches_range(l, listing_price, f.price_min, f.price_max):
        return False
    if not _matches_range(l, listing_surface, f.surface_min, f.surface_max):
        return False
    if not _matches_range(l, listing_rooms, f.rooms_min, f.rooms_max):
        return False
    if not _matches_range(l, listing_bedrooms, f.bedrooms_min, f.bedrooms_max):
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

    if f.furnished is not None and listing_furnished(l) is not f.furnished:
        return False

    # Vehicle labels are compared through `fold` (lowercase + accents
    # stripped): leboncoin writes "Citroën" and "Électrique", callers type
    # "Citroen" and "electrique". A raw comparison matched neither, so a
    # brand or fuel spelled without its accents returned an empty search
    # while the URL had asked leboncoin for exactly the right cars.
    if f.brand:
        brand = listing_brand(l)
        if not brand or car_fold(f.brand) not in car_fold(brand):
            return False
    if f.model:
        m = listing_model(l)
        if not m or car_fold(f.model) not in car_fold(m):
            return False
    if not _matches_range(l, listing_mileage, f.mileage_min, f.mileage_max):
        return False
    if not _matches_range(l, listing_year, f.year_min, f.year_max):
        return False
    if f.fuel:
        fl = listing_fuel(l)
        if not fl or fold(f.fuel) not in fold(fl):
            return False
    if f.gearbox:
        g = listing_gearbox(l)
        if not g or gearbox_asked(f.gearbox) not in fold(g):
            return False
    if f.vehicle_type:
        vt = listing_vehicle_type(l)
        if not vt or fold(f.vehicle_type) not in fold(vt):
            return False

    if f.seller_kind and l.seller and l.seller.kind:
        if l.seller.kind.lower() != f.seller_kind.lower():
            return False

    if f.near and l.location and l.location.lat is not None and l.location.lng is not None:
        distance = haversine_m(f.near.lat, f.near.lng, l.location.lat, l.location.lng)
        if distance > f.near.radius_m:
            return False

    return True
