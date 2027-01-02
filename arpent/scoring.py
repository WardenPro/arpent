"""Ranking model for the underpriced detectors.

Replaces "percent below the median, sorted descending", which put the wrong
things on top: a 126 m² flat at 397 €/m² and a 400 000 km car at 300 € both
scored above 80% "discount" with `confidence: high`. Neither is a bargain —
one is a viager or a ruin, the other is scrap.

Four ideas, in order of how much they matter:

1. **Penalise, never exclude.** A listing that trips a flag stays in the
   result set; it just sinks. Exclusion hides information and a regex is
   never certain enough to justify it. Every applied penalty is reported
   with the text that triggered it, so a wrong call is visible and
   arguable rather than silent.

2. **Penalties are graded by *why* the price is low.** A viager is
   structurally 40-60% below market — cheap for a reason that never becomes
   a gain, so it is crushed. "Travaux à prévoir" is a real discount the
   buyer can act on, so it is barely touched.

3. **Robust statistics.** `(median - x) / (1.4826 · MAD)` instead of a raw
   percentage. The threshold then scales with how dispersed the local market
   actually is, so a heterogeneous neighbourhood stops manufacturing
   false positives.

4. **Confidence measures comparability, not sample size.** A 24 m² studio
   compared against every flat in the commune had `confidence: high` purely
   because the cohort was large. What matters is whether the candidate
   looks like the cohort it is being priced against.

Pure functions, no I/O — everything here is unit-tested offline.
"""
from __future__ import annotations

import hashlib
import math
import re
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Optional

# Scale factor making MAD a consistent estimator of σ for normal data.
MAD_SCALE = 1.4826

# A real bargain sits ~1.5-3 MAD below the local median. Much further than
# that and "mislabelled, encumbered or broken" is a better explanation than
# "underpriced", so the score is damped back down. This catches the cases
# the keyword tables miss, which is most of them.
IMPLAUSIBLE_KNEE_Z = 3.5
IMPLAUSIBLE_HARD_Z = 8.0
IMPLAUSIBLE_FLOOR = 0.15


@dataclass(frozen=True)
class Penalty:
    """One applied demotion. `factor` multiplies the score (1.0 = no effect)."""
    flag: str
    factor: float
    reason: str


@dataclass(frozen=True)
class _Rule:
    flag: str
    pattern: re.Pattern
    factor: float
    note: str
    # Matched up to the end of a mention: the words are there, but about
    # something other than what is sold (an office nearby, a dead radio).
    unless: Optional[re.Pattern] = None


def _rule(flag: str, factor: float, pattern: str, note: str, unless: Optional[str] = None) -> _Rule:
    return _Rule(flag, re.compile(pattern, re.I), factor, note,
                 re.compile(rf"(?:{unless})\Z", re.I) if unless else None)


# ------------------------------------------------------------- denied mentions
#
# « jamais accidentée », « aucuns travaux à prévoir », « viager : non » hold the
# words of a rule and say the opposite. A negation only counts when it touches
# the mention, give or take the small words listed here: in « pas de clé, ne
# démarre pas » or « non viabilisé, loué » it is about something else. A line
# break ends its reach too, so « Ascenseur : non » cannot deny the next line.
_GAP = r"(?:[^\S\r\n]+|-)"
NEGATION = (
    r"(?:\b(?:non|pas|jamais|aucune?s?|sans|ni|hors|rien|z[ée]ro|(?:libre|exempte?|franc)\s+de)"
    r"|\bn['’]\w+\s+plus)" + _GAP +
    r"(?:(?:de|du|des|la|le|les|une?|en|dans|[àa]|aux?|par|pour|tou(?:t|te|s|tes)|aucune?s?"
    r"|[ée]t[ée]|eu|encore|actuellement|gros|petits?|v[ée]hicule|bien|vendue?|d[ée]clar[ée]e?"
    r"|situ[ée]e?|class[ée]e?|soumise?|grev[ée]e?|concern[ée]e?)" + _GAP + r"|[dl]['’]\s?){0,5}"
)
ANSWERED_NO = r"\w{0,3}(?:\(\w{1,3}\))?\s*:\s*(?:non|aucune?s?|n[ée]ant)\s*(?:[.,;/|)\n-]|$)"
_NEGATED = re.compile(NEGATION + r"\Z", re.I)
_ANSWERED_NO = re.compile(ANSWERED_NO, re.I)
# « occupé par le vendeur, libre à la vente »: the owner lives there and leaves.
# It must say so: alone, « occupé par le vendeur » may be a viager, and « libre
# au décès » is one.
_OWNER_IN = r"occup[ée]e?\s+par\s+le\s+(?:vendeur|propri[ée]taire)"
_FREE_AT_SALE = (
    r"(?:(?:vendue?|livr[ée]e?)\s+libre\b|libre\s+(?:[àa]\s+(?:la\s+(?:vente|signature)|l['’]acte)"
    r"|au\s+jour\s+de\s+(?:la\s+vente|l['’]acte)|de\s+suite|imm[ée]diatement|(?:au|le)\s+\d|sous\s+\d))"
)
_ASIDE = r"\s*[,;(-]?\s*(?:(?:mais|et|bien|sera|actuellement)\s+){0,3}"
OWNER_LEAVES = rf"(?:{_OWNER_IN}{_ASIDE}{_FREE_AT_SALE}|\b{_FREE_AT_SALE}{_ASIDE}{_OWNER_IN})"
_OWNER_LEAVES = re.compile(OWNER_LEAVES, re.I)
# How far back a mention looks for its context. A constant, so that an ad
# repeating the same word stays linear to read.
_CONTEXT_CHARS = 90

# « gros travaux effectués »: the work is behind, not ahead.
_NOT_DONE = (
    r"(?!\s+(?:(?:ont|a|est|sont|d[ée]j[àa]|[ée]t[ée]|tous|r[ée]cemment)\s+){0,3}"
    r"(?:neufs?\b|(?:re)?faite?s?\b|effectu[ée]|r[ée]alis[ée]|chang[ée]|remplac[ée]|termin[ée]|r[ée]cents?\b))"
)

# « proche commerces et bureaux », « en lisière de bois »: the surroundings.
_NEAR = (
    r"\b(?:proches?|pr[èe]s|[àa]\s+(?:c[ôo]t[ée]|deux\s+pas|proximit[ée](?:\s+imm[ée]diate)?"
    r"|\d+\s*(?:m|km|mn|min|minutes?|m[èe]tres))|en\s+(?:bordure|lisi[èe]re)|face|vue|donnant"
    r"|limitrophe|voisine?)"
)
_ARTICLES = (
    r"(?:\s+(?:de|du|des|la|le|les|une?|d['’]une?|[àa]|aux?|sur|tou(?:t|te|s|tes)"
    r"|zones?|quartiers?|parcs?|immeubles?)){0,5}"
)


def _nearby(mention: str) -> str:
    return (rf"{_NEAR}{_ARTICLES}(?:[^,.;:!?\n]{{1,40}}?\s(?:et|ou){_ARTICLES})?"
            rf"\s+(?:[dl]['’])?(?:{mention})")


def _mention(pattern: re.Pattern, text: str, unless: Optional[re.Pattern] = None) -> Optional[re.Match]:
    """The first match that is neither denied nor about something else.

    One real mention is enough: « jamais accidentée … vendue accidentée » keeps
    its penalty. The context is only read around a match, so the many ads that
    match nothing cost exactly what the pattern costs.
    """
    m = pattern.search(text)
    while m:
        start = max(0, m.start() - _CONTEXT_CHARS)
        if not (_NEGATED.search(text, start, m.start()) or _ANSWERED_NO.match(text, m.end())
                or (unless and unless.search(text, start, m.end()))
                or any(o.start() <= m.start() and m.end() <= o.end()
                       for o in _OWNER_LEAVES.finditer(text, start, m.end() + _CONTEXT_CHARS))):
            return m
        m = pattern.search(text, m.end())
    return None


# ---------------------------------------------------------------- real estate

# Ordered most → least severe. Factors are deliberately far apart: the point
# is that a viager can never outrank an ordinary flat needing a kitchen.
IMMO_RULES: tuple[_Rule, ...] = (
    _rule("viager", 0.03,
          r"\bviager\b|bouquet\s+et\s+rente|rente\s+viag|occup[ée]\s+par\s+le\s+vendeur",
          "viager: décote structurelle, l'occupant reste"),
    # Same failure as a viager for a different reason: the displayed price is
    # the bouquet, not the property. Measured on ad 3202448152 — bouquet 45 000
    # + 7 990 of fees = the 52 990 € shown, against a stated market value of
    # 160 000 €. Read as a price it is a 69 % discount; read correctly it is a
    # payment plan. The viager rule missed it because "bouquet et rente" needs
    # both words adjacent, and a vente à terme says "bouquet" then
    # "mensualités". Catching the payment plan itself is what generalises.
    _rule("vente_a_terme", 0.03,
          r"vente\s+[àa]\s+terme|pay[ée]\s+(?:par|[àa])\s+terme"
          r"|bouquet[^.\n]{0,60}mensualit|mensualit[^.\n]{0,60}bouquet"
          r"|paiement\s+[ée]chelonn",
          "vente à terme: le prix affiché est le bouquet, pas le bien"),
    _rule("nue_propriete", 0.03,
          r"nue[\s-]?propri[ée]t[ée]|d[ée]membrement|usufruit",
          "nue-propriété: pas de jouissance avant extinction de l'usufruit"),
    _rule("terrain_seul", 0.05,
          r"terrain\s+(?:constructible|à\s+b[âa]tir|nu|seul)|^terrain\b",
          "terrain: pas de bâti, prix au m² non comparable"),
    _rule("residence_loisirs", 0.10,
          r"mobil[\s-]?home|chalet\s+de\s+loisirs?|r[ée]sidence\s+de\s+(?:tourisme|loisirs?)"
          r"|\bcamping\b|habitation\s+l[ée]g[èe]re|\bhll\b|parcelle\s+de\s+loisirs?",
          "résidence de loisirs / mobil-home: pas de foncier, €/m² sans rapport",
          unless=_nearby("camping")),
    _rule("local_commercial", 0.10,
          r"local\s+commercial|fonds\s+de\s+commerce|bail\s+commercial|murs\s+commerciaux"
          # The size or « à vendre » is read along, so that `unless` lets
          # « proche commerces, bureaux de 120 m² » through as offices for sale.
          r"|local\s+professionnel|\bbureaux\b(?:\s+(?:[àa]\s+vendre|(?:de\s+)?\d+\s*m))?"
          r"(?!\s+[àa]\s+proximit[ée]\s*(?:[.,;!\n]|$))|entrep[ôo]t",
          "local commercial: autre marché que le logement",
          # « 4 chambres, 2 bureaux » are rooms of a house.
          unless=_nearby(r"bureaux|entrep[ôo]t")
          + r"|\bchambres?\b[^.;:!?\n]{0,40}\bbureaux"
          rf"|{_NEAR}[^.;:!?\n]{{0,60}}\b(?:commerces?|[ée]coles?|transports?|commodit[ée]s|services|restaurants?)"
          rf"\s*(?:,|\set|\sou){_ARTICLES}\s*bureaux"),
    _rule("adjudication", 0.20,
          r"adjudication|vente\s+aux\s+ench[èe]res|ench[èe]res\s+publiques|\blicitation\b",
          "vente aux enchères: prix affiché = mise à prix, pas un prix de marché"),
    _rule("parking_cave", 0.05,
          r"^\s*(?:vends?\s+|vente\s+)?(?:parking|garage|box|cave|emplacement)\b"
          r"|\b(?:parking|box|cave)\s+(?:à\s+vendre|en\s+vente)\b",
          "lot de stationnement/cave: pas comparable à du logement"),
    _rule("occupe_loue", 0.35,
          r"\b(?:lou[ée]|occup[ée])\b(?![\s-]*(?:libre|vide))|locataire\s+en\s+place"
          r"|bail\s+en\s+cours|vendu\s+lou[ée]",
          "bien occupé: pas de jouissance immédiate",
          # « peut être loué 600 € » is a prospect, not a tenant.
          unless=r"\b[êe]tre\s+(?:\w+ment\s+)?(?:lou|occup)[ée]"),
    _rule("indivision", 0.50,
          r"\bindivision\b|sortie\s+d[eu]\s+indivision",
          "indivision: accord de tous les indivisaires requis"),
    _rule("immeuble_rapport", 0.60,
          r"immeuble\s+(?:de\s+rapport|entier)|\bmultilots?\b",
          "immeuble entier: autre marché, €/m² non comparable"),
    _rule("travaux_lourds", 0.70,
          rf"gros\s+travaux{_NOT_DONE}"
          r"|[àa]\s+r[ée]habiliter|[àa]\s+r[ée]nover\s+enti[èe]rement"
          r"|insalubre|arr[êe]t[ée]\s+de\s+p[ée]ril|[àa]\s+d[ée]molir",
          "gros œuvre: budget travaux du même ordre que le prix"),
    # Deliberately near 1.0 — this is an actionable discount, not a trap.
    _rule("travaux", 0.90,
          r"travaux\s+[àa]\s+pr[ée]voir|[àa]\s+rafra[îi]chir|[àa]\s+moderniser"
          rf"|quelques\s+travaux{_NOT_DONE}"
          r"|[àa]\s+r[ée]nover|besoin\s+de\s+travaux",
          "travaux à prévoir: décote réelle et exploitable"),
)

# --------------------------------------------------------- land and parking
#
# `terrain_seul` (x0.05) and `parking_cave` (x0.05) above exist because a plot
# or a garage used to be priced against dwellings, where its €/m² is nonsense.
# Now that each is priced against its own DVF population (see market.BASIS_*),
# applying them again would punish a plot for being a plot — twice.
#
# Selected from IMMO_RULES by flag rather than copied: an encumbrance is an
# encumbrance whatever is being sold, and a wording fix should land in every
# table at once.
_ENCUMBRANCES = (
    "viager", "vente_a_terme", "nue_propriete", "adjudication",
    "occupe_loue", "indivision",
)
_shared = tuple(r for r in IMMO_RULES if r.flag in _ENCUMBRANCES)

# A bouquet, a starting bid or a buyer's budget is not the price of a home.
_SPECIAL_SALES = {
    "viager": "Viager",
    "vente_a_terme": "Vente à terme",
    "nue_propriete": "Nue-propriété",
    "adjudication": "Vente aux enchères",
}
SPECIAL_SALES = [(r.pattern, _SPECIAL_SALES[r.flag]) for r in _shared if r.flag in _SPECIAL_SALES]
# Ignoring word boundaries lets re skip to literal prefixes. Only the original rules decide.
_SALE_HINT = re.compile("|".join(p.pattern.replace(r"\b", "") for p, _ in SPECIAL_SALES))
BUYER_TITLE = re.compile(
    r"^\s*(?:(?:je|nous)\s+)?(?:re)?cherch(?:e|ons)\s+(?:[àa]\s+acheter\s+)?"
    r"(?:(?:un|une|des)\s+)?(?:appart(?:ement)?s?|maisons?|studios?|terrains?|"
    r"immeubles?|garages?|parkings?|[tf]\d|bien immobilier)\b", re.I,
)

# « 1 € »: a placeholder, not an asking price. Neither a value nor a move from or to it means anything.
SYMBOLIC_PRICE = 1


def sale_warning(row: dict) -> Optional[str]:
    """Why the advertised amount cannot be valued or financed as a sale.

    A row may carry what the store read in its words (`sale_read`, see `sale_mark`). Words
    it found ordinary under the rules of this build are not read again, for every answer
    and every ad of it: only the price, which the mark leaves out, can still warn. Any
    other mark, or none, and the words are read here."""
    if row.get("kind") != "for_sale":
        return None
    ordinary = row.get("sale_read") == ORDINARY_WORDS
    # equivalent mutant: the fallback "XXXX" matches neither a buyer request nor a special sale.
    title = row.get("title") or ""
    if not ordinary and BUYER_TITLE.match(title):
        return "Demande d’achat"
    if row.get("price") is not None and row["price"] <= SYMBOLIC_PRICE:
        return "Prix symbolique"
    if ordinary:
        return None
    # equivalent mutant: appending "XXXX" after the space matches no special sale pattern.
    text = f"{title} {row.get('description') or ''}"
    # These three letters match i or s with re.I but not with str.lower().
    if not _SALE_HINT.search(text.lower()) and not any(ch in text for ch in "İıſ"):
        return None
    for pattern, label in SPECIAL_SALES:
        if _mention(pattern, text):
            return label
    return None


# Names the words above. A mark left by other words compares with no price
# (`duck.comparable_sql`) until it is replaced (`store.read_sales`), so a new wording needs
# no migration. Only words count: after a change of the code of `sale_warning` or
# `_mention`, raise the "1" below.
SALE_RULES = hashlib.sha256("\n".join([
    "1", BUYER_TITLE.pattern, *(p.pattern for p, _ in SPECIAL_SALES), NEGATION, ANSWERED_NO, OWNER_LEAVES,
]).encode()).hexdigest()[:8]


# The mark of words that warn of nothing, the only one `sale_warning` takes at its word:
# the mark of words that warn does not say of what.
ORDINARY_WORDS = f"{SALE_RULES}:0"


# A sale the store has yet to read: never read, or read with other rules. The one
# definition, in SQL that SQLite (`store._read_sales`) and DuckDB (`duck.unread_sale_sql`)
# both take.
UNREAD_WORDS_SQL = f"coalesce(substr(sale_read, 1, {len(SALE_RULES)}), '') <> '{SALE_RULES}'"


def sale_mark(title: Optional[str], description: Optional[str]) -> str:
    """What `sale_warning` reads in the words of a sale, to store: the rules, then 1 if
    it warns. Not the price, which moves on its own and which SQL compares fast."""
    warned = sale_warning({"kind": "for_sale", "title": title, "description": description})
    return f"{SALE_RULES}:{int(warned is not None)}"


LAND_RULES: tuple[_Rule, ...] = _shared + (
    # The single biggest value cliff in French land, and it is almost always
    # written in the ad: a non-constructible plot is worth a few € per m²
    # against a few hundred for a serviced one, in the same street.
    _rule("non_constructible", 0.15,
          r"non[\s-]+constructible|inconstructible|non[\s-]+viabilisable"
          # « zone a urbaniser » without its accent is not the zone A of a PLU.
          r"|zone\s+(?:agricole|naturelle|[an]\b(?!\s+(?:urbaniser|b[âa]tir|construire|am[ée]nager|lotir)\b))|terrain\s+agricole"
          r"|\bbois\b|p[âa]ture|pr[ée]\s+(?:de\s+)?fauche",
          "terrain non constructible: autre marché, prix au m² sans rapport",
          unless=_nearby(r"bois|p[âa]ture|zone\s+(?:agricole|naturelle|[an])")
          # « abri de jardin en bois », « ossature bois »: the material, not the wood.
          + r"|\b(?:abri|chalet|cabane|cabanon|maison|ossature|structure|construction|charpente|bardage"
          r"|cl[ôo]ture|portail|terrasse|hangar|grange|b[âa]timent|appentis|garage|carport|pergola"
          r"|chauffage|po[êe]le)s?(?:(?:\s+(?!(?:et|ou|sur|avec|parcelles?|terrains?)\b)[^\s,.;:!?()]+){0,3}"
          r"\s+(?:en|[àa]|au))?\s+bois"),
    _rule("loisirs", 0.10,
          r"mobil[\s-]?home|parcelle\s+de\s+loisirs?|terrain\s+de\s+loisirs?"
          r"|\bcamping\b|habitation\s+l[ée]g[èe]re|\bhll\b",
          "terrain de loisirs: pas de droit à construire",
          unless=_nearby("camping")),
    _rule("zone_inondable", 0.80,
          r"zone\s+inondable|\bppri\b|risque\s+d[e']inondation",
          "zone inondable: constructibilité et assurance contraintes"),
    _rule("non_viabilise", 0.80,
          r"non[\s-]+viabilis|[àa]\s+viabiliser|sans\s+assainissement(?!\s+[àa]\s)"
          r"|assainissement\s+[àa]\s+(?:faire|pr[ée]voir|cr[ée]er)"
          r"|hors\s+r[ée]seaux",
          "terrain non viabilisé: raccordements à la charge de l'acheteur"),
    _rule("servitude", 0.90,
          r"servitude|droit\s+de\s+passage|mitoyennet[ée]\s+contest",
          "servitude: usage du terrain grevé"),
)

# A garage or a parking space: no DPE, no works, no land rules — only who
# actually gets to use it, and how it is being sold.
PARKING_RULES: tuple[_Rule, ...] = _shared

# Pricing basis (see `market`) → the table that applies to it. `market.BUILT`
# etc. are strings, kept as literals here so scoring does not import market.
RULES_BY_BASIS: dict[str, tuple[_Rule, ...]] = {
    "built": IMMO_RULES,
    "land": LAND_RULES,
    "unit": PARKING_RULES,
}


# Applied on the DPE letter rather than the text.
DPE_PENALTY: dict[str, tuple[float, str]] = {
    "F": (0.94, "DPE F: passoire, location interdite à terme"),
    "G": (0.88, "DPE G: passoire, location déjà restreinte"),
}

# ---------------------------------------------------------------------- cars

# « clim HS » is a repair; « véhicule HS », « 206 HS » is a wreck. The parts are
# listed rather than the wrecks: any model name can come before « HS », and an
# unlisted part errs on the cautious side, as every « HS » used to. Left out on
# purpose: gearbox, clutch, timing, head gasket. Without them the car is stuck.
_PARTS = (
    r"clim\w*|(?:auto)?radios?|poste|gps|[ée]crans?|compteurs?|l[èe]ve[\s-]vitres?|vitres?|r[ée]tro\w*"
    r"|essuie|lunette|centralisation|fermeture|serrures?|poign[ée]es?|cl[ée]s?|t[ée]l[ée]commandes?"
    r"|(?:anti)?brouillards?|phares?|feux?|ampoules?|[ée]clairage|plafonnier|capteurs?|sondes?|airbags?"
    r"|abs|esp|batterie|alternateur|d[ée]marreur|alarme|antenne|haut-parleurs?|enceintes?|bluetooth"
    r"|cam[ée]ra|radars?|r[ée]gulateur|klaxon|prise|allume|jauge|afficheur|commandes?|commodo|boutons?"
    r"|pneus?|jantes?|freins?|disques?|plaquettes?|amortisseurs?|rotules?|triangles?|roulements?"
    r"|direction\s+assist[ée]e|silencieux|pot|[ée]chappement|catalyseur|fap|vanne|compresseur|turbo"
    r"|radiateur|chauffage|ventil\w*|bobines?|bougies?|toit|capote|hayon|v[ée]rins?|si[èe]ges?|bo[îi]te\s+[àa]\s+gants"
)
# Up to three words between the part and « HS » (« vitre avant droite HS »), but
# never past the car or its engine: « clim et moteur HS » is still a wreck.
_PART_WORDS = r"(?:[^\S\n]+(?!(?:et|ou|hs|moteur|v[ée]hicule|voiture)\b)[^\s,.;:!?()+/]+){0,3}[^\w.,;!?\n]+"

CAR_RULES: tuple[_Rule, ...] = (
    _rule("epave_pieces", 0.02,
          r"pour\s+pi[èe]ces|pi[èe]ces\s+d[ée]tach[ée]es(?!\s+(?:neuves|fournies|incluses|chang[ée]es|remplac[ée]es)\b)|[ée]pave|moteur\s+(?:hs|cass|serr)"
          r"|ne\s+d[ée]marre\s+p(?:as|lus)|ne\s+roule\s+p(?:as|lus)|\bhs\b",
          "épave / pièces: le véhicule ne roule pas",
          # The MG HS is a model, and a bill for parts is a car looked after.
          unless=r"\bfactures?\s+(?:(?:de|des|toutes|les)\s+){1,3}pi[èe]ces\s+d[ée]tach[ée]es|"
          rf"\b(?:{_PARTS}){_PART_WORDS}hs|\bmg[\s-]+hs"
          r"|\b(?:support|calculateur|capteur|sonde|ventilateur)\s+moteur\s+hs"),
    _rule("accidente", 0.08,
          r"accident[ée]|sinistr[ée]|carte\s+grise\s+barr[ée]e|v[ée]hicule\s+gag[ée]"
          r"|\bvge?\b|\bvei\b|proc[ée]dure\s+vge?",
          "accidenté / gagé: revente et assurance compromises"),
    _rule("sans_ct", 0.25,
          r"sans\s+(?:ct|contr[ôo]le\s+technique)|ct\s+(?:refus[ée]|non\s+fait|[àa]\s+faire)"
          r"|contr[ôo]le\s+technique\s+(?:refus[ée]|non\s+fait)|non[\s-]+roulant",
          "CT absent ou refusé: remise en conformité à la charge de l'acheteur"),
    _rule("export", 0.40,
          r"pour\s+export|export\s+(?:uniquement|only)|marchand\s+uniquement",
          "export uniquement: pas de revente sur le marché domestique"),
    _rule("moteur_travaux", 0.60,
          r"distribution\s+[àa]\s+(?:faire|pr[ée]voir)|embrayage\s+[àa]\s+"
          r"|turbo\s+hs|bo[îi]te\s+[àa]\s+(?!\s*(?:gants|\d))|voyant\s+moteur|fum[ée]e\s+(?:blanche|bleue)"
          rf"|joint\s+de\s+culasse{_NOT_DONE}",
          "panne mécanique annoncée: budget réparation significatif"),
)


def text_penalties(text: Optional[str], rules: Sequence[_Rule]) -> list[Penalty]:
    """Every rule `text` really states (see `_mention`), in table order.

    All matches are collected rather than stopping at the first: a listing
    that is both a viager AND needs work should carry both explanations.
    """
    if not text:
        return []
    out: list[Penalty] = []
    for r in rules:
        m = _mention(r.pattern, text, r.unless)
        if m:
            out.append(Penalty(r.flag, r.factor, f"{r.note} (« {m.group(0).strip()} »)"))
    return out


def combine_penalties(penalties: Iterable[Penalty]) -> float:
    """Multiply the factors. Independent problems compound; a floor keeps a
    heavily-flagged listing rankable rather than pinned at exactly zero."""
    factor = 1.0
    for p in penalties:
        factor *= p.factor
    return max(factor, 0.001)


# ------------------------------------------------------------------ statistics

def median(xs: Sequence[float]) -> float:
    return statistics.median(xs)


def mad(xs: Sequence[float], center: Optional[float] = None) -> float:
    """Median absolute deviation. 0 when fewer than 2 points."""
    if len(xs) < 2:
        return 0.0
    c = median(xs) if center is None else center
    return statistics.median([abs(x - c) for x in xs])


def robust_z(value: float, cohort: Sequence[float]) -> Optional[float]:
    """How many robust deviations BELOW the cohort median `value` sits.

    Positive = cheaper than the market. None when the cohort cannot support
    a dispersion estimate. Falls back to a percentage-derived scale when the
    MAD is zero (an all-identical cohort), so a degenerate sample does not
    silently produce an infinite z.
    """
    if len(cohort) < 3:
        return None
    med = median(cohort)
    if med <= 0:
        return None
    spread = MAD_SCALE * mad(cohort, med)
    if spread <= 0:
        # Degenerate cohort: treat a 10% gap as one deviation. Deliberately
        # conservative — an identical-price cohort is weak evidence.
        spread = 0.10 * med
    return (med - value) / spread


def implausibility_damping(z: float) -> float:
    """Discount scores that are too good to be a real listing.

    A genuine bargain lands 1.5-3 MAD under the local median. At 8 MAD the
    likeliest explanations are a mislabelled lot, an encumbrance or a scam,
    none of which the keyword tables can be relied on to catch.
    """
    if z <= IMPLAUSIBLE_KNEE_Z:
        return 1.0
    if z >= IMPLAUSIBLE_HARD_Z:
        return IMPLAUSIBLE_FLOOR
    span = IMPLAUSIBLE_HARD_Z - IMPLAUSIBLE_KNEE_Z
    return 1.0 - (1.0 - IMPLAUSIBLE_FLOOR) * (z - IMPLAUSIBLE_KNEE_Z) / span


# --------------------------------------------------------------- comparability

def dimension_fit(
    value: Optional[float],
    cohort_values: Sequence[float],
    *,
    min_tolerance: float,
) -> float:
    """0..1 — how typical `value` is for the cohort on one dimension.

    Uses the cohort's own dispersion as the yardstick, with `min_tolerance`
    as a floor so a tight cohort does not reject everything near it.
    Unknown values score 0.5: missing data is neither evidence for nor
    against comparability.
    """
    if value is None or len(cohort_values) < 3:
        return 0.5
    med = median(cohort_values)
    tol = max(MAD_SCALE * mad(cohort_values, med), min_tolerance)
    if tol <= 0:
        return 0.5
    delta = abs(value - med) / tol
    return 1.0 / (1.0 + delta * delta)


def proximity_fit(radius_m: Optional[float], half_weight_m: float = 800.0) -> float:
    """0..1 — how local the reference actually is.

    A median drawn from sales within 300 m is a real neighbourhood price; one
    that had to reach 3 km to find enough comparables is closer to a commune
    average and should not carry the same weight.
    """
    if radius_m is None:
        return 0.5
    ratio = max(radius_m, 0.0) / half_weight_m
    return 1.0 / (1.0 + ratio * ratio)


def comparability(fits: Sequence[float]) -> float:
    """Geometric mean of the per-dimension fits.

    Geometric, not arithmetic: one badly mismatched dimension should drag
    the whole thing down. A 24 m² studio priced off a cohort of family flats
    is not 'half comparable', it is not comparable.
    """
    vals = [max(f, 1e-6) for f in fits if f is not None]
    if not vals:
        return 0.5
    return math.exp(sum(math.log(v) for v in vals) / len(vals))


# Sales (or ads) from which the size of a cohort stops limiting the confidence.
FULL_COHORT = 30


def confidence(
    *,
    cohort_size: int,
    cohort_values: Sequence[float],
    comparability_score: float,
) -> tuple[float, str]:
    """(0..1, label). Combines sample size, dispersion and comparability.

    Dispersion matters on its own: a cohort whose prices vary by ±60% cannot
    support a confident call however many rows it holds.
    """
    size_factor = min(1.0, cohort_size / FULL_COHORT)

    dispersion_factor = 0.4
    if len(cohort_values) >= 3:
        med = median(cohort_values)
        if med > 0:
            cv = (MAD_SCALE * mad(cohort_values, med)) / med
            dispersion_factor = max(0.2, 1.0 - min(1.0, cv / 0.6))

    raw = size_factor * dispersion_factor * comparability_score
    return raw, confidence_label(raw)


def confidence_label(raw: float) -> str:
    """The label for a confidence already computed.

    Split out of `confidence` because the car detector re-weights the raw value
    after the fact — an external price quote that disagrees with the cohort
    lowers it (see hedonic.anchor_bias) — and the label has to follow rather
    than keep the thresholds in two places.
    """
    return "high" if raw >= 0.55 else ("medium" if raw >= 0.28 else "low")


# --------------------------------------------------------------------- scoring

def final_score(
    *,
    z: Optional[float],
    confidence_raw: float,
    penalty_factor: float,
) -> float:
    """Ranking key. 0 for anything at or above the local median.

    Multiplicative on purpose: a strong discount on an incomparable or
    encumbered listing is not a strong signal, and no amount of confidence
    rescues a viager.
    """
    if z is None or z <= 0:
        return 0.0
    return z * implausibility_damping(z) * confidence_raw * penalty_factor


def explain(penalties: Sequence[Penalty]) -> list[dict]:
    """Serialisable penalty list for the MCP payload."""
    return [
        {"flag": p.flag, "factor": round(p.factor, 3), "reason": p.reason}
        for p in penalties
    ]


# ------------------------------------------------------- map and MCP grades


@dataclass(frozen=True)
class Grade:
    """One listing's ranking fields, before the caller shapes a payload.

    Carries the raw numbers rather than rounded ones: `detect_underpriced`
    reports `score` to 3 decimals and the map to 4, and rounding at the seam
    would have made that a difference in the model instead of a difference in
    presentation.
    """
    value: float
    cohort_median: float
    z: Optional[float]
    decote_pct: float
    comparability: float
    confidence_raw: float
    confidence: str
    penalties: list[Penalty]
    penalty_factor: float
    score: float


def _grade(
    *, value: float, reference: float, z: Optional[float], decote_pct: float,
    comp: float, cohort_size: int, cohort_values: Sequence[float], penalties: list[Penalty],
) -> Grade:
    conf_raw, conf_label = confidence(
        cohort_size=cohort_size, cohort_values=cohort_values, comparability_score=comp,
    )
    penalty_factor = combine_penalties(penalties)
    return Grade(
        value=value, cohort_median=reference, z=z, decote_pct=decote_pct,
        comparability=comp, confidence_raw=conf_raw, confidence=conf_label,
        penalties=penalties, penalty_factor=penalty_factor,
        score=final_score(z=z, confidence_raw=conf_raw, penalty_factor=penalty_factor),
    )


def grade_car(
    *, price: float, year: int, mileage_km: int, reference: float, z: Optional[float],
    cohort_size: int, prices: Sequence[float], years: Sequence[int], kms: Sequence[int],
    text: str,
) -> Grade:
    """Grade against a fitted price or a nearest-neighbour median.

    Check both dimensions even with a fit: a model trained on 2015–2021
    cars can still extrapolate a price for a 2004 car it never saw.
    """
    comp = comparability([
        dimension_fit(mileage_km, kms, min_tolerance=20_000.0),
        dimension_fit(year, years, min_tolerance=2.0),
    ])
    return _grade(
        value=price, reference=reference, z=z, decote_pct=(reference - price) / reference * 100.0,
        comp=comp, cohort_size=cohort_size, cohort_values=prices,
        penalties=text_penalties(text, CAR_RULES),
    )


_BUILT_SURFACE_TOLERANCE_M2 = 10.0
_LAND_SURFACE_TOLERANCE_M2 = 50.0
_LAND_SURFACE_TOLERANCE_PCT = 0.25


def _dimension_tolerance(basis: str, surface: Optional[float]) -> Optional[float]:
    """Floor for the surface fit, or None when surface is not a dimension here.

    A parking is priced whole, so its habitable surface is not part of what
    makes it comparable — scoring it is scoring noise, and for the many boxes
    listed without one it was scoring a missing value. Land scales with the
    parcel: ±10 m² is the whole story on a studio and nothing at all on 800 m²
    of field.
    """
    if basis == "unit":
        return None
    if basis == "land":
        return max(_LAND_SURFACE_TOLERANCE_M2,
                   (surface or 0.0) * _LAND_SURFACE_TOLERANCE_PCT)
    return _BUILT_SURFACE_TOLERANCE_M2


def property_value(price: float, surface: Optional[float], basis: str) -> float:
    """The asking price in the cohort's unit, before any scoring."""
    if basis == "unit":
        return price
    if surface is not None and surface > 0:
        return price / surface
    raise ValueError(f"basis {basis!r} needs a positive surface, got {surface!r}")


def property_discount_pct(value: float, median_value: float) -> float:
    return (median_value - value) / median_value * 100.0 if median_value else 0.0


def grade_property(
    *,
    price: float,
    surface: Optional[float],
    basis: str,
    cohort_values: Sequence[float],
    cohort_surfaces: Sequence[float] = (),
    radius_m: Optional[float] = None,
    cohort_median: Optional[float] = None,
    text: Optional[str] = None,
    dpe: Optional[str] = None,
) -> Grade:
    """Grade one property listing against its cohort.

    `basis` is `market.BUILT` / `LAND` / `UNIT` — as a string, so this module
    keeps not importing `market`. It decides three things at once: what `price`
    is divided by, which penalty table applies, and whether surface counts
    towards comparability at all.

    `cohort_median` defaults to the median of `cohort_values`; the map passes
    the one its SQL already computed rather than recomputing it here.

    A non-`unit` basis needs a positive surface — that is what the price is
    divided by. Callers already filter on it (a flat with no surface is not
    gradeable), so a missing one here is a caller bug and says so rather than
    silently dividing by a stand-in.
    """
    value = property_value(price, surface, basis)
    median_value = median(cohort_values) if cohort_median is None else cohort_median

    fits = [proximity_fit(radius_m)]
    tolerance = _dimension_tolerance(basis, surface)
    if tolerance is not None:
        fits.insert(0, dimension_fit(surface, cohort_surfaces,
                                     min_tolerance=tolerance))
    penalties = []
    # Only built property carries a diagnosis. A letter on a plot or a box came
    # from a mislabelled ad, not from a DPE.
    letter = (dpe or "").strip().upper()
    if basis == "built" and letter in DPE_PENALTY:
        factor, note = DPE_PENALTY[letter]
        penalties.append(Penalty(f"dpe_{letter.lower()}", factor, note))
    grade = _grade(
        value=value, reference=median_value, z=robust_z(value, cohort_values),
        decote_pct=property_discount_pct(value, median_value),
        comp=comparability(fits), cohort_size=len(cohort_values),
        cohort_values=cohort_values, penalties=penalties,
    )
    return with_property_text(grade, basis, text)


def with_property_text(grade: Grade, basis: str, text: Optional[str]) -> Grade:
    """Finish a text-free property grade, preserving the original penalty order."""
    rules = RULES_BY_BASIS[basis]
    if not text:
        return grade
    penalties = text_penalties(text, rules)
    if not penalties:
        return grade
    penalties.extend(grade.penalties)  # DPE comes last, including in the product.
    factor = combine_penalties(penalties)
    score = final_score(z=grade.z, confidence_raw=grade.confidence_raw, penalty_factor=factor)
    return replace(grade, penalties=penalties, penalty_factor=factor, score=score)
