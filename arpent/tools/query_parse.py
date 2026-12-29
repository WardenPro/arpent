"""Free text from the search box → explorer filters and the chips that show them.

« appartement vue mer à La Ciotat moins de 400k » becomes
`{property_type: apartment, city: la ciotat, q: "vue mer", price_max: 400000}`
and three chips the user can remove one by one — the reference capture's
« Appartement × · La Ciotat × · Vue mer × ».

Deterministic rules, no LLM: the box must answer instantly and offline, and
the assistant (lot 4) is where open-ended phrasing goes. What the rules do not
recognise is not dropped silently: leftover words become keywords, so they
still narrow the search and appear as a chip the user can remove.

City detection checks candidate phrases against the DVF grid and cached listings,
so « la » in « La Ciotat » is kept while « à la plage » is not read as a town.

Distances to a station or a school (« à moins de 10 min à pied d'une gare »,
« près d'un collège ») are read first of all: their numbers would otherwise be
taken for a price — « moins de 500 m » for 500 M€, « 10 min » for 10 €.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any, Optional

from .. import cars
from ..text import fold
from ..trims import _BRANDS as CAR_BRANDS

# Words that carry no filter: politeness, verbs of searching, articles — and
# the comparison words a bound leaves behind when its number went elsewhere
# (« au moins 3 pièces » : the rooms take « 3 pièces », « moins » is noise).
STOP = frozenset("""
    je j cherche recherche cherchons voudrais veux trouve trouver moi nous un une des
    de du d le la les l a au aux en dans sur pour avec et ou proche pres vers
    bien biens annonce annonces achat acheter vente vendre pas cher bon bonne
    qui que quel quelle environ autour secteur quartier ville commune
    moins plus partir max maximum min minimum budget sous jusqu mois
""".split())

# CacheQuery.q's max_length: a longer keyword string is a 422 for the explorer.
MAX_Q = 200

PROPERTY_WORDS = {
    "apartment": ("appartement", "appartements", "appart", "apparts", "studio",
                  "studios", "duplex", "loft", "lofts", "t1", "t2", "t3", "t4",
                  "t5", "f1", "f2", "f3", "f4", "f5"),
    "house": ("maison", "maisons", "villa", "villas", "pavillon", "pavillons"),
    "immeuble": ("immeuble", "immeubles"),
    "land": ("terrain", "terrains", "parcelle", "parcelles"),
    "parking": ("parking", "parkings", "garage", "garages", "box"),
}
PROPERTY_LABELS = {"apartment": "Appartement", "house": "Maison", "land": "Terrain",
                   "parking": "Parking", "immeuble": "Immeuble"}
RENT_WORDS = ("location", "louer", "loyer", "locations")
# A car query switches the mode, like a rent word: without it the search runs
# on real estate and finds nothing. A brand also says « car », and stays a
# keyword so it still narrows the search (the title names the brand).
CAR_WORDS = ("voiture", "voitures", "auto", "autos", "automobile", "automobiles",
             "vehicule", "vehicules")

# Multi-word phrases first, within a feature too: « vue sur la mer » must win
# over « mer », « programme neuf » over « neuf ».
FEATURES = {
    "vue mer": ("vue sur la mer", "vue sur mer", "vues mer", "vus mer", "vue mer"),
    "vue montagne": ("vue sur la montagne", "vue sur montagne", "vue montagne"),
    "bord de mer": ("bord de mer", "pieds dans l eau", "front de mer"),
    "piscine": ("piscine",), "jardin": ("jardin",), "terrasse": ("terrasse",),
    "balcon": ("balcon",), "ascenseur": ("ascenseur",), "cave": ("cave",),
    "garage": ("avec garage",), "neuf": ("programme neuf", "neuf"),
    "travaux": ("a renover", "travaux"),
}

# One amount: « 300 000 », « 300.000 », « 1,5 », « 180000 ». Thousands go by
# groups of three, so « 200 000 3 pièces » stops before the 3; and never in
# the middle of a number, or « 50 m2 » would backtrack into a price of 5.
_AMOUNT = r"(\d{1,3}(?:[\s.,]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)(?![.,]?\d)"
# Longest unit first, and whole: « 1,5 millions » is not « m » + « illions ».
_UNIT = r"(millions?|keur|k€|k|m€|m)(?![a-z0-9])"
_NUM = rf"{_AMOUNT}\s*(?:{_UNIT})?"
_CURRENCY = r"\s*(?:€|eur\b|(?:d\s+)?euros?\b)?"
# Never a surface: « moins de 50 m2 » is read by _SURFACE, which runs first.
_NOT_AREA = r"(?!\s*(?:m2|m²|metres?))"
_PRICE_MAX = re.compile(rf"\b(?:moins de|max(?:imum)?|jusqu a|budget|sous)\s+{_NUM}{_NOT_AREA}{_CURRENCY}")
_PRICE_MIN = re.compile(rf"\b(?:plus de|min(?:imum)?|a partir de)\s+{_NUM}{_NOT_AREA}{_CURRENCY}")
# A budget said without « moins de »: « maison 250k », « 1,2 M€ », « 300 000 € ».
# It needs a money unit — a bare number is a postcode, a year or a count — and
# not the bare « m », which is as often metres.
_PRICE_BARE = re.compile(
    rf"\b{_AMOUNT}\s*(?:(millions?|keur|k€|k|m€)(?![a-z0-9]){_CURRENCY}|(?:€|eur\b|euros?\b))")
# No bare « m »: « 1,2 M » is a price in millions, not 2 m².
_SURFACE = re.compile(r"\b(?:(plus de|min(?:imum)?|au moins|moins de|max(?:imum)?)\s+)?(\d{1,4})\s*(?:m2|m²|metres? carres?)")
# « T3 » / « F3 » are read with the property words (they also mean a flat).
# Read before the prices, bound words included: « plus de 3 pièces » is a room
# count, not a price floor of 3 €.
_ROOMS = re.compile(r"\b(?:(?:plus de|au moins|min(?:imum)?|a partir de)\s+)?(\d)\s*(?:pieces?|p)\b")
_ZIP = re.compile(r"\b(\d{5})\b")
_DEPT = re.compile(r"\b(?:dept|departement|dpt)\s*(2[ab]|\d{2,3})\b")
_DPE = re.compile(r"\bdpe\s*(?:max\s*)?([a-g])\b")

# « meublé » as people type it, accent or not. « location vide » and « loué vide »
# say it too, while « vide » alone is a cellar's, a view's or a « vide-grenier ».
_EITHER = re.compile(r"\b(?:meublee?s? (?:ou|et) (?:non meublee?s?|non|vides?|pas)"
                     r"|(?:non meublee?s?|vides?) (?:ou|et) meublee?s?)\b")
_NOT_THE_HOME = re.compile(r"\b(?:cuisine|kitchenette)(?: (?:equipee|amenagee|et))* meublee\b")
_UNFURNISHED = re.compile(r"\b(?:non|pas) meublee?s?\b"
                          r"|\b(?:locations?|louer|louee?s?) (?:vides?|nue?s?)\b(?! greniers?\b)")
_FURNISHED = re.compile(r"\bmeublee?s?\b")
_BUY = re.compile(r"\b(?:achats?|acheter|achete|ventes?|vendre|vendue?s?|investir|investissement)\b")
MAX_RENT = 10_000  # above, a budget is a purchase price

CommuneLookup = Callable[[str], Optional[str]]

# ------------------------------------------------------------- proximity

# Metres per minute: walking unless said otherwise.
SPEEDS = {"pied": 80, "marche": 80, "velo": 250, "voiture": 500}
WALK_M_PER_MIN = SPEEDS["pied"]
# « proche de la gare », with no figure.
NEAR_DEFAULT_M = 1000
# « à deux pas de l'école ».
NEAR_TIGHT_M = 500
# cache_search.CacheFilters' bounds.
DISTANCE_MIN_M, DISTANCE_MAX_M = 50, 25_000

# What can be near, most specific first: « école maternelle » before « école ».
# A word, never a piece of one: « garage » is no station, and a bare « école »
# with no distance or « près » before it (« rue de l'École ») is no filter.
_TARGETS: list[tuple[str, str, Optional[str]]] = [
    (r"gares?(?:\s+sncf)?|stations?\s+sncf", "station_max_m", None),
    (r"(?:ecoles?\s+)?maternelles?", "school_max_m", "maternelle"),
    (r"(?:ecoles?\s+)?(?:primaires?|elementaires?)", "school_max_m", "elementaire"),
    (r"colleges?", "school_max_m", "college"),
    (r"lycees?", "school_max_m", "lycee"),
    (r"ecoles?|groupes?\s+scolaires?", "school_max_m", None),
]
_TARGET = "|".join(f"(?P<t{i}>{pat})" for i, (pat, _f, _l) in enumerate(_TARGETS))
# « de la », « d'un », « des », « du », or nothing (« proche gare »).
_LINK = r"(?:\s+(?:de|du|des|d))?(?:\s+(?:la|le|les|l|un|une|ma|mon))?\s+"
_MODE = r"(?:\s+(?:a|en|de)\s+(?P<{name}>pied|marche|velo|voiture))?"
_HOW_FAR = (r"(?:\ba\s+)?(?:(?:moins\s+de|max(?:imum)?|maxi)\s+)?"
            r"(?P<num>\d+(?:[.,]\d+)?)\s*"
            r"(?P<unit>kms?|kilometres?|m|metres?|mn|mins?|minutes?)\b" + _MODE.format(name="mode"))
# « à 10 min à pied d'une gare », « moins de 500 m de l'école ».
_DISTANCE_TO = re.compile(rf"{_HOW_FAR}{_LINK}\b(?:{_TARGET})\b" + _MODE.format(name="mode2"))
# « gare à 10 min », « une école à moins de 300 m ».
_TARGET_AT = re.compile(rf"\b(?:{_TARGET})\b\s+{_HOW_FAR}")
# « proche gare », « près de la gare », « à deux pas d'une école ».
_NEAR = re.compile(r"\b(?P<near>proche|pres|a\s+cote|a\s+proximite|non\s+loin|pas\s+loin"
                   rf"|a\s+deux\s+pas){_LINK}\b(?:{_TARGET})\b")
# « … de la gare et des écoles »: one more target, at the same distance.
_AND = re.compile(rf"\s*(?:,|\bet\b|\bou\b)(?:{_LINK}|\s*)\b(?:{_TARGET})\b")

LEVEL_LABELS = {None: "École", "maternelle": "École maternelle",
                "elementaire": "École élémentaire", "college": "Collège", "lycee": "Lycée"}


def _amount(digits: str, unit: Optional[str]) -> Optional[float]:
    """« 300 000 » / « 300.000 » → 300000 ; with a unit the separator is a
    decimal point instead: « 1,2 M » → 1 200 000."""
    raw = re.sub(r"\s", "", digits).rstrip(".,")
    unit = (unit or "").lower()
    if unit and raw.count(",") + raw.count(".") == 1:
        raw = raw.replace(",", ".")
    else:
        raw = re.sub(r"[.,]", "", raw)
    try:
        value = float(raw or 0)
    except ValueError:
        return None
    if unit.startswith("k"):
        value *= 1_000
    elif unit.startswith("m"):
        value *= 1_000_000
    return value or None


def _take(pattern: re.Pattern, text: str) -> tuple[Optional[re.Match], str]:
    m = pattern.search(text)
    if not m:
        return None, text
    return m, (text[: m.start()] + " " + text[m.end():])


def _numbers(text: str, filters: dict, chips: list) -> str:
    text = _surface(text, filters, chips)
    m, text = _take(_ROOMS, text)
    rooms_chip = None
    if m:
        rooms = int(m.group(1))
        filters["rooms_min"] = rooms
        rooms_chip = {"field": "rooms_min", "label": f"{rooms} pièces et +"}
    m, text = _take(_PRICE_MAX, text)
    if m and (v := _amount(m.group(1), m.group(2))):
        filters["price_max"] = v
        chips.append({"field": "price_max", "label": f"≤ {_euros(v)}"})
    m, text = _take(_PRICE_MIN, text)
    if m and (v := _amount(m.group(1), m.group(2))):
        filters["price_min"] = v
        chips.append({"field": "price_min", "label": f"≥ {_euros(v)}"})
    if "price_max" not in filters and "price_min" not in filters:
        m, text = _take(_PRICE_BARE, text)
        if m and (v := _amount(m.group(1), m.group(2))):
            filters["price_max"] = v
            chips.append({"field": "price_max", "label": f"≤ {_euros(v)}"})
    # The chips keep their old order: prices, then rooms.
    if rooms_chip:
        chips.append(rooms_chip)
    return text


def _surface(text: str, filters: dict, chips: list) -> str:
    m, text = _take(_SURFACE, text)
    if m:
        is_max = (m.group(1) or "").startswith(("moins", "max"))
        field = "surface_max" if is_max else "surface_min"
        filters[field] = float(m.group(2))
        chips.append({"field": field, "label": f"{'≤' if is_max else '≥'} {m.group(2)} m²"})
    return text


def _metres(m: re.Match[str]) -> Optional[int]:
    """A distance phrase's metres, within the search's bounds."""
    raw = float(m.group("num").replace(",", "."))
    unit = m.group("unit")
    if unit.startswith("k"):
        metres = raw * 1000
    elif unit == "m" or unit.startswith("metre"):
        metres = raw
    else:
        mode = m.groupdict().get("mode") or m.groupdict().get("mode2") or "pied"
        metres = raw * SPEEDS[mode]
    if metres <= 0:
        return None
    return int(min(max(round(metres), DISTANCE_MIN_M), DISTANCE_MAX_M))


def _target(m: re.Match[str]) -> tuple[str, Optional[str]]:
    i = next(i for i in range(len(_TARGETS)) if m.group(f"t{i}"))
    return _TARGETS[i][1], _TARGETS[i][2]


def distance_label(metres: float) -> str:
    """« 500 m », « 1 km », « 1,5 km » — the chips' wording, the site's too."""
    if metres < 1000:
        return f"{int(metres)} m"
    return f"{metres / 1000:.1f}".rstrip("0").rstrip(".").replace(".", ",") + " km"


def proximity_chip(field: str, metres: float, level: Optional[str] = None) -> dict[str, str]:
    what = "Gare" if field == "station_max_m" else LEVEL_LABELS.get(level, "École")
    return {"field": field, "label": f"{what} ≤ {distance_label(metres)}"}


def _proximity(text: str, filters: dict, chips: list) -> str:
    """Take out every « near a station / a school » phrase, set its filter."""
    def apply(field: str, level: Optional[str], metres: Optional[int]) -> None:
        if metres is None or field in filters:
            return  # the first phrase wins: one distance per kind of place
        filters[field] = metres
        if field == "school_max_m" and level:
            filters["school_level"] = level
        chips.append(proximity_chip(field, metres, level))

    for _ in range(4):
        m = _DISTANCE_TO.search(text) or _TARGET_AT.search(text)
        metres = _metres(m) if m else None
        if m is None:
            m = _NEAR.search(text)
            if m is None:
                break
            metres = NEAR_TIGHT_M if "deux" in m.group("near") else NEAR_DEFAULT_M
        apply(*_target(m), metres)
        end = m.end()
        while more := _AND.match(text, end):
            apply(*_target(more), metres)
            end = more.end()
        text = text[: m.start()] + " " + text[end:]
    return text


def _euros(v: float) -> str:
    return f"{v:,.0f} €".replace(",", "\u202f")


def _codes(text: str, filters: dict, chips: list) -> str:
    m, text = _take(_DEPT, text)
    if m:
        filters["department"] = m.group(1).upper()
        chips.append({"field": "department", "label": f"Dépt. {m.group(1).upper()}"})
    m, text = _take(_ZIP, text)
    if m:
        filters["zipcode"] = m.group(1)
        chips.append({"field": "zipcode", "label": m.group(1)})
    m, text = _take(_DPE, text)
    if m:
        filters["dpe_max"] = m.group(1).upper()
        chips.append({"field": "dpe_max", "label": f"DPE {m.group(1).upper()} ou mieux"})
    return text


def _furnished(text: str, filters: dict, chips: list) -> str:
    """« T2 meublé », « non meublé », « location vide ». « Meublé ou non » asks
    for both, so it filters nothing; a let named with it stays one."""
    text = _EITHER.sub(" ", text)
    kitchen = _NOT_THE_HOME.search(text)
    m, rest = _take(_UNFURNISHED, text)
    if m is None and kitchen is None:
        m, rest = _take(_FURNISHED, text)
        value = True
    else:
        value = False
    if m is None:
        return text
    filters["furnished"] = value
    chips.append({"field": "furnished", "label": "Meublé" if value else "Non meublé"})
    # The state of a home is what a tenant asks for: « T2 meublé » is a rental,
    # unless the words or the budget say a purchase.
    # equivalent mutant: a missing budget read as 1 € is as far under MAX_RENT as 0 €
    if not _BUY.search(text) and filters.get("price_max", 0) <= MAX_RENT:
        filters["kind"] = "for_rent"
    return rest


def _features(text: str) -> tuple[list[str], str]:
    found = []
    for name, phrases in FEATURES.items():
        for phrase in phrases:
            pat = re.compile(rf"\b{re.escape(phrase)}\b")
            if pat.search(text):
                found.append(name)
                text = pat.sub(" ", text)
                break
    return found, text


def _words_filters(words: list[str], filters: dict, chips: list) -> list[str]:
    rest = []
    for w in words:
        ptype = next((p for p, ws in PROPERTY_WORDS.items() if w in ws), None)
        if ptype and "property_type" not in filters:
            filters["property_type"] = ptype
            chips.append({"field": "property_type", "label": PROPERTY_LABELS[ptype]})
            if w[0] in "tf" and w[1:].isdigit() and "rooms_min" not in filters:
                filters["rooms_min"] = int(w[1:])
                chips.append({"field": "rooms_min", "label": f"{w[1:]} pièces et +"})
        elif w in RENT_WORDS:
            filters["kind"] = "for_rent"
        elif w in CAR_WORDS and cars.enabled():
            filters["kind"] = "car"
        elif not ptype:
            if w in CAR_BRANDS and cars.enabled():
                filters["kind"] = "car"
            rest.append(w)
    return rest


def _city(words: list[str], lookup: Optional[CommuneLookup]) -> tuple[Optional[tuple[str, str]], list[str]]:
    """Longest run of words naming a commune, keeping « la » in « La Ciotat »."""
    runs = [(" ".join(words[i:i + size]).replace("œ", "oe"), i, i + size)
            for size in range(min(4, len(words)), 0, -1)
            for i in range(len(words) - size + 1) if size > 1 or words[i] not in STOP]
    if lookup is None:
        lookup = _communes([phrase for phrase, _, _ in runs]).get
    for phrase, start, end in runs:
        if name := lookup(phrase):
            return (phrase, name), words[:start] + words[end:]
    return None, words


def parse(text: str, lookup: Optional[CommuneLookup] = None) -> dict[str, Any]:
    """`{"filters": {...CacheQuery fields}, "chips": [{field, label, value?}]}`."""
    filters: dict[str, Any] = {}
    chips: list[dict[str, str]] = []
    folded = fold(text)[:300].replace("-", " ").replace("'", " ")
    near_chips: list[dict[str, str]] = []
    folded = _proximity(folded, filters, near_chips)
    folded = _numbers(folded, filters, chips)
    folded = _codes(folded, filters, chips)
    folded = _furnished(folded, filters, chips)
    features, folded = _features(folded)
    words = re.findall(r"\w+", folded)
    words = _words_filters(words, filters, chips)
    city, words = _city(words, lookup)
    if city:
        # Keep the commune's own spelling in the chip and in saved searches.
        filters["city"] = city[1]
        chips.append({"field": "city", "label": city[1]})
    chips += near_chips
    leftovers = [w for w in words if w not in STOP and len(w) > 2 and not w.isdigit()]
    terms: list[str] = []
    for term in features + leftovers:
        # Whole terms only, up to what CacheQuery accepts: the tail of a long
        # sentence is dropped rather than turning the whole search into a 422.
        if len(", ".join([*terms, term])) > MAX_Q:
            break
        terms.append(term)
    if terms:
        filters["q"] = ", ".join(terms)
        chips += [{"field": "q", "value": t, "label": t.capitalize()} for t in terms]
    return {"filters": filters, "chips": chips}


def _communes(phrases: list[str]) -> dict[str, str]:
    """Look up all phrases together. Normalize each distinct town once, rather
    than every cell of the grid once per phrase. Outside DVF (e.g. Mulhouse),
    active listings supply the spelling: the town of their site's label
    (`duck.town_key`). The longest match still wins in _city."""
    if not phrases:
        return {}
    from ..duck import commune_sql, query, town_key, town_labels, town_name

    # Only the fixed SQL for the columns is interpolated. The phrases are bound below.
    name = commune_sql("commune", parent=True)  # equivalent mutant: DuckDB ignores identifier case
    towns = {phrase: town_key(phrase) for phrase in phrases}
    wanted = set(towns.values())
    # The labels of the ads that name one of those towns, each with its key.
    named = {label: city for label, (_, city) in town_labels().items() if city in wanted}
    # DVF's names grouped first: each is keyed once, not once per sale cell.
    rows = query(
        f"""WITH communes AS MATERIALIZED (
                SELECT commune, sum(n) AS weight FROM dvf_h3 WHERE res = 8 GROUP BY commune
            ), names AS MATERIALIZED (
                SELECT commune, {name} AS name, weight, 0 AS source FROM communes
            )
            SELECT commune, name, source, weight FROM names
            WHERE name IN (SELECT unnest(?))
            UNION ALL
            SELECT city, NULL, 1, count(*) FROM lbc.listings
            WHERE kind IN ('for_sale', 'for_rent') AND removed_at IS NULL
              AND city IN (SELECT unnest(?::VARCHAR[])) GROUP BY city
            ORDER BY source, weight DESC, commune""",  # nosec B608
        (phrases, list(named)),
    )
    dvf: dict[str, str] = {}
    ads: dict[str, str] = {}
    for r in rows:
        if r.get("source"):
            names, key, spelled = ads, named[r["commune"]], town_name(r["commune"])
        else:
            names, key, spelled = dvf, r["name"], r["commune"]
        # equivalent mutant: re.I ignores the case of the arrondissement suffix in the pattern.
        names.setdefault(key, re.sub(r"\s+\d+(?:er|e|eme)?\s+arrondissement$", "",
                                    spelled, flags=re.I))
    return {phrase: dvf.get(phrase) or ads[key] for phrase, key in towns.items()
            if phrase in dvf or key in ads}


def dvf_commune_lookup(phrase: str) -> Optional[str]:
    """Single-name lookup for callers outside the parser."""
    from ..duck import commune_key

    key = commune_key(phrase)
    return _communes([key]).get(key)
