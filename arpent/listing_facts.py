"""What an ad says about its rents — read in its text, never guessed.

An immeuble de rapport at Mulhouse got its cash-flow from rents the model
copied itself: two rents « HC » and an estimated one « CC » added into one
total, three rented garages forgotten. This module reads the figures the ad
writes — lots and their rents (HC or CC), charges, rented garages, taxe
foncière, « vendu loué », DPE — each with `quote`, the exact passage it comes
from. Deterministic and local: regular expressions over the title and the
description, no model.

What it cannot settle it does not settle: a rent « charges comprises » with no
amount of charges, an estimated or potential rent, « 3 garages 150 € » (each,
or the three?), a total that is not the sum of the lots. Each goes into
`unclear` with its passage and the reason, for the model to say, not to fill.

`check_quote` is the other half: a lot that claims to come from the ad
(`source: "annonce"`) is accepted by the cash-flow only if its quote is in the
ad and holds its amount, so the model can no longer invent a rent or add two
of them silently.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Optional

# A rent of one lot, a month: below is not a rent (a 2e étage), above is a price.
MIN_RENT, MAX_RENT = 10.0, 10_000.0
MAX_TOTAL_YEAR = 500_000.0
# The longest quote kept whole; a longer clause is cut around its amount.
QUOTE_CHARS = 200
# Lots and their total agree within this share (rounding, a forgotten euro).
TOTAL_TOLERANCE = 0.02
DPE_CLASSES = tuple("ABCDEFG")

WORDS = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6,
         "sept": 7, "huit": 8, "neuf": 9, "dix": 10}
_COUNT = r"(\d{1,2}|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix)"

# 1 250 € · 1.250 € · 16 020 euros · 410e · 410,50 € · 16 k€. Not « 2e étage »,
# not the 3 of « T3 » (a letter right before), not a surface.
_NUM = r"\d{1,3}(?:[ \u00a0\u202f.]\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?"
_SPACES = re.compile(r"[ \u00a0\u202f]")
# 1.250 or 1.250,50: dots of thousands, not decimals.
_DOTTED = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?")
_MONEY = re.compile(
    rf"(?<![\w.,])({_NUM})\s?(k\s?)?(?:€|euros?\b|eur\b|e\b(?!\s*(?:étage|etage|ét\b|et\b)))",
    re.I)

_HC = re.compile(r"\bh\.?\s?c\b\.?|hors[\s-]+charges?", re.I)
_CC = re.compile(r"\bc\.?\s?c\b\.?|charges?\s+(?:compris|inclus)\w*|\bcac\b|tout\s+compris|"
                 r"\bttc\b", re.I)
_YEAR = re.compile(r"par\s+an\b|/\s*an\b|annuel\w*|l'an\b|par\s+ann[ée]e|/\s*ann[ée]e", re.I)
_MONTH = re.compile(r"par\s+mois|/\s*mois|mensuel\w*|/\s*m\b", re.I)
_EACH = re.compile(r"chacune?s?\b|l'unit[ée]|pi[eè]ce\b|par\s+(?:garage|box|place|lot|cave)", re.I)
# « 40 € de charges », not « 625 € charges comprises », a rent.
_CHARGES_AFTER = re.compile(r"\W{0,3}(?:de\s+)?(?:charges?|provisions?)\b(?!\s+(?:compris|inclus))",
                            re.I)

_ROLES = {
    "tax": re.compile(r"taxe\s+fonci[eè]re|\bt\.?\s?f\b\.?|imp[oô]ts?\s+fonciers?", re.I),
    "charges": re.compile(r"charges?|copropri[ée]t[ée]|provisions?", re.I),
    "price": re.compile(r"\bprix\b|\bfai\b|honoraires|frais|travaux|net\s+vendeur|\bvaleur\b|"
                        r"\bvendu\b(?!\s+lou)|co[uû]t|budget|financ|apport|mensualit|cr[ée]dit|"
                        r"r[ée]nov|\bachat\b|\bacqu[ié]", re.I),
    "rent": re.compile(r"loyers?|lou[ée]e?s?\b|locations?|rapport\w*|revenus?|encaiss\w*|"
                       r"per[çc]u\w*|rentr[ée]es?|locatif\w*|\bbaux\b|\bbail\b", re.I),
}
_POTENTIAL = re.compile(r"estim\w*|potentiel\w*|possible|pourrai\w*|pourra\b|envisag\w*|"
                        r"th[ée]orique\w*|\blibres?\b|vacants?|à\s+louer|valeur\s+locative|"
                        r"projet[ée]e?s?|apr[eè]s\s+travaux", re.I)
_TOTAL = re.compile(r"total\w*|ensemble|global\w*|l'immeuble|revenus?\s+locatifs?|"
                    r"[ée]tat\s+locatif", re.I)
_PLURAL_RENT = re.compile(r"loyers|revenus", re.I)

# The kind of a lot: the word the ad names it by.
_KINDS = (
    ("garage", re.compile(r"\b(?:garages?|box(?:es)?|parkings?|places?\s+de\s+(?:parking|"
                          r"stationnement)|stationnements?|emplacements?)\b", re.I)),
    ("autre", re.compile(r"\bcaves?\b", re.I)),
    ("local", re.compile(r"\b(?:locaux|local(?:\s+commercial|\s+professionnel)?|commerces?|"
                         r"boutiques?|bureaux?|cabinet)\b", re.I)),
    ("logement", re.compile(r"\b(?:[TF]\s?\d(?:\s?bis)?|studios?|appartements?|apparts?|"
                            r"logements?|duplex|maisons?|pavillons?)\b", re.I)),
)
_LET = re.compile(r"lou[ée]e?s?\b", re.I)
_FLOOR = re.compile(r"rez[\s-]de[\s-]chauss[ée]e|\brdc\b|\b\d{1,2}\s?(?:er|e|[èe]me)\s+[ée]tage|"
                    r"\bsous[\s-]sol|\bcombles?\b", re.I)

# A count written right before a lot (« 3 garages »), or before « x » (« 6 x 60 € »).
_COUNT_BEFORE = re.compile(rf"{_COUNT}\s+$", re.I)
_TIMES = re.compile(rf"{_COUNT}\s*[x×]\s*$", re.I)
_INCLUDED = re.compile(r"\bdont\b", re.I)  # « 625 € dont 40 € de charges »
_UNITS = re.compile(rf"(?<![\w,.]){_COUNT}\s+(appartements|logements|studios|apparts|"
                    r"unit[ée]s\s+d'habitation|lots\s+d'habitation)\b", re.I)
_RENTED = re.compile(r"vendu\s+lou[ée]e?s?|enti[eè]rement\s+lou[ée]e?s?|int[ée]gralement\s+"
                     r"lou[ée]e?s?|tous?\s+lou[ée]e?s?|actuellement\s+lou[ée]e?s?|lou[ée]e?s?\s+"
                     r"actuellement|locataires?\s+en\s+place|baux?\s+en\s+cours|"
                     r"bail\s+en\s+cours", re.I)
_FREE = re.compile(r"vendu\s+libre|libre\s+de\s+toute\s+occupation|libre\s+[àa]\s+la\s+vente|"
                   r"vide\s+de\s+tout\s+occupant|libre\s+d'occupation", re.I)
_DPE = re.compile(r"(?i:\bDPE|classe\s+[ée]nerg[ée]tique|classe\s+[ée]nergie|"
                  r"diagnostic\s+de\s+performance\s+[ée]nerg[ée]tique)\s*(?:\(?\s*(?i:classe)\s*)?"
                  r"[:=-]?\s*([A-G])\b")

# Where one clause ends: a new line, a sentence, a semicolon, a bullet.
_BREAK = re.compile(r"\n+|(?<=[.!?])\s+(?=[A-ZÀ-ÝÉ0-9•*-])|;\s*|\s[•·–—|]\s|•|\s-\s")


@dataclass
class _Amount:
    value: float
    start: int
    end: int
    basis: Optional[str] = None  # "hc" | "cc"
    period: Optional[str] = None  # "mois" | "an"
    each: bool = False


@dataclass
class _Lot:
    kind: str
    label: str
    monthly: float  # the rent of a month, as `amount` gives it
    amount: float  # as written, a `period`
    basis: Optional[str]
    period: str
    quote: str
    charges: Optional[float] = None
    count: int = 1
    each: bool = False
    potential: bool = False


# ------------------------------------------------------------------ amounts

def _number(raw: str, thousand: bool) -> float:
    s = _SPACES.sub("", raw)
    if _DOTTED.fullmatch(s):
        s = s.replace(".", "")
    v = float(s.replace(",", "."))
    return v * 1000 if thousand else v


_CLAUSE_END = re.compile(r"[\n;!?]|\.\s")
NEAR_WORDS, BEFORE_WORDS = 4, 3


def amounts(text: str) -> list[_Amount]:
    """Every sum of money in `text`, with what is written right after it
    (HC/CC, a month or a year, « chacun », « de charges »)."""
    found = [_Amount(_number(m.group(1), bool(m.group(2))), m.start(), m.end())
             for m in _MONEY.finditer(text)]
    for i, a in enumerate(found):
        nxt = found[i + 1].start if i + 1 < len(found) else len(text)
        prv = found[i - 1].end if i else 0
        # Counted in words, not characters: the same passage, its spaces
        # collapsed (`check_quote`), reads the same.
        after = _CLAUSE_END.split(text[a.end:nxt])[0]
        near = " ".join(after.split()[:NEAR_WORDS])
        before = " ".join(_CLAUSE_END.split(text[prv:a.start])[-1].split()[-BEFORE_WORDS:])
        hc, cc = _HC.search(near), _CC.search(near)
        if hc or cc:
            # equivalent mutant: `<=` too, as HC (h…) and CC (c…, t…) never start alike
            a.basis = "hc" if hc and (not cc or hc.start() < cc.start()) else "cc"
        elif _HC.search(before) or _CC.search(before):
            a.basis = "hc" if _HC.search(before) else "cc"
        if _YEAR.search(near) or not _MONTH.search(near) and _YEAR.search(before):
            a.period = "an"
        elif _MONTH.search(near) or _MONTH.search(before):
            a.period = "mois"
        a.each = bool(_EACH.search(near))
    return found


# ------------------------------------------------------------------ clauses

def _clauses(text: str) -> list[tuple[int, int]]:
    spans, start = [], 0
    for m in _BREAK.finditer(text):
        spans.append((start, m.start()))
        start = m.end()
    spans.append((start, len(text)))
    return [(s, e) for s, e in spans if text[s:e].strip()]


def _clause_at(text: str, pos: int) -> tuple[int, int]:
    """The clause of `pos`, where a word starts: never inside a break, which
    starts with a space, a new line, « ; » or « • »."""
    # equivalent mutant: `pos <= s[1]` too, as `pos` is never where a break starts
    return next(s for s in _clauses(text) if s[0] <= pos < s[1])


def _quote(text: str, span: tuple[int, int], a: Optional[_Amount] = None) -> str:
    s, e = span
    if a is not None and e - s > QUOTE_CHARS:
        s = max(s, a.start - 120)
        e = min(e, a.end + 60)
        # Cut between words, never into the amount: a clause with no space
        # (a reference, a link) is cut where it must.
        while span[0] < s < a.start and not text[s - 1].isspace():
            s += 1
        while a.end < e < span[1] and not text[e].isspace():
            e -= 1
    return text[s:e].strip(" \t\n-•*·–—:,")


def _count(word: str) -> int:
    """« 3 » or « trois » → 3."""
    return WORDS.get(word.lower()) or int(word)


def _last(pattern: re.Pattern[str], text: str) -> Optional[re.Match[str]]:
    matches = list(pattern.finditer(text))
    return matches[-1] if matches else None


def _role(gap: str) -> Optional[str]:
    """The role of an amount: the keyword written closest before it, the basis
    words (« hors charges ») taken out first, as they hold « charges »."""
    # equivalent mutant: any filler instead of " ", as no basis word is glued
    # to the letters of a role word (« HCprix »)
    plain = _CC.sub(" ", _HC.sub(" ", gap))
    # (where its keyword ends, role): no word is the keyword of two roles.
    found = [(m.end(), role) for role, pattern in _ROLES.items() if (m := _last(pattern, plain))]
    return max(found)[1] if found else None


def _kind(gap: str) -> Optional[tuple[str, str, int]]:
    """(kind, label, count) of the lot named last before an amount."""
    found = [(m, kind) for kind, pattern in _KINDS if (m := _last(pattern, gap))]
    if not found:
        return None
    m, kind = max(found, key=lambda f: f[0].end())
    count = 1
    c = _COUNT_BEFORE.search(gap[:m.start()])
    if c:
        count = _count(c.group(1))
    label = " ".join(m.group(0).split())
    if kind == "logement" and re.fullmatch(r"[TtFf]\s?\d.*", label):
        label = label[0].upper() + label[1:].replace(" ", "")
    else:
        label = label.lower()
    return kind, label, count


# ------------------------------------------------------------------ extract

def extract(title: Optional[str], description: Optional[str],
            attributes: Optional[dict[str, Any]] = None,
            dpe: Optional[str] = None) -> dict[str, Any]:
    """The rental facts of one ad, each with the passage it was read in.

    `attributes`: the site's structured fields when known (`get_listing`);
    `dpe`: the label the cache already holds."""
    text = "\n".join(t for t in (title, description) if t and t.strip())
    facts: dict[str, Any] = {"units": None, "lots": [], "rent_total": None, "charges": None,
                             "property_tax_annual": None, "rented": None, "dpe": None,
                             "unclear": []}
    unclear: list[dict[str, Any]] = facts["unclear"]
    lots: list[_Lot] = []
    found = amounts(text)
    # An ad said rented: a lot it names with an amount, and no other word, is
    # a rent (« T2 : 450 € »), its basis unknown.
    let = _RENTED.search(text) is not None
    header_role: Optional[str] = None
    unpriced: list[tuple[str, str, str]] = []  # (kind, label, quote) said rented, no amount
    for span in _clauses(text):
        # equivalent mutant: `<= span[1]` too, as an amount starts with a digit, a break never
        mine = _distinct(text, [a for a in found if span[0] <= a.start < span[1]])
        clause = text[span[0]:span[1]]
        if not mine:
            role = _role(clause)
            if clause.rstrip().endswith(":") and role:
                header_role = role
            elif role is not None:
                header_role = None
            if said := _unpriced(text, span, clause):
                unpriced.append(said)
            continue
        prev_end, prev_role = span[0], header_role
        last_lot: Optional[_Lot] = None
        group: Optional[_Lot] = None  # « 2 appartements loués 400 € et 450 € »
        for a in mine:
            gap = text[prev_end:a.start]
            role = ("charges" if _CHARGES_AFTER.match(text, a.end, span[1])
                    else _role(gap) or prev_role)
            if role is None and (a.basis or a.period == "mois"
                                 or let and _kind(gap) is not None):
                role = "rent"
            quote = _quote(text, span, a)
            if role == "charges" and last_lot is not None and last_lot.charges is None:
                _attach_charges(last_lot, a, gap)
            elif role == "charges":
                if facts["charges"] is None:
                    facts["charges"] = {"amount": a.value, "period": a.period, "quote": quote}
                else:
                    _unclear(unclear, "charges", quote,
                             "plusieurs montants de charges dans l'annonce")
            elif role == "tax":
                _tax(facts, a, quote)
            elif role == "rent":
                last_lot = _rent(facts, lots, a, gap, text[span[0]:a.start], quote, len(mine))
                if group is not None and _kind(gap) is None and not a.each:
                    # The next rent of an enumeration: one lot each, not a total.
                    group.count, group.label = 1, _singular(group.label)
                    if last_lot is not None:
                        last_lot.kind, last_lot.label = group.kind, group.label
                else:
                    group = last_lot if last_lot and last_lot.count > 1 and not last_lot.each \
                        else None
            prev_end = a.end
            prev_role = role if role in ("rent", "charges", "tax") else prev_role
        if said := _unpriced(text, span, text[prev_end:span[1]]):
            unpriced.append(said)
    out_lots = []
    for lot in lots:
        out_lots.extend(_emit(lot, unclear))
    facts["lots"] = out_lots
    for kind, label, quote in unpriced:
        if not any(lot["kind"] == kind for lot in out_lots):
            _unclear(unclear, label, quote, "dit loué, sans loyer chiffré dans l'annonce")
    _units(facts, text)
    _rented(facts, text)
    _dpe(facts, text, attributes, dpe)
    _consistency(facts)
    facts["summary"] = _summary(facts)
    return facts


def _distinct(text: str, mine: list[_Amount]) -> list[_Amount]:
    """The amounts of a clause without those that only convert the one before
    them, a month to a year or back: « 1 334 € par mois, soit 16 020 € par an »
    is one rent. Within 1 € a month, as two totals that agree."""
    kept: list[_Amount] = []
    for a in mine:
        if kept and _converts(kept[-1], a) and _kind(text[kept[-1].end:a.start]) is None:
            continue
        kept.append(a)
    return kept


def _converts(before: _Amount, a: _Amount) -> bool:
    """`a` is `before` over another period: one a year, the other not."""
    if (before.period == "an") == (a.period == "an"):
        return False
    year, month = (before, a) if before.period == "an" else (a, before)
    return abs(year.value / 12 - month.value) <= 1


def _unclear(unclear: list[dict[str, Any]], about: str, quote: str, reason: str,
             amount: Optional[float] = None) -> None:
    """One entry per passage and reason: three rents of one line are said once."""
    if any(u["quote"] == quote and u["reason"] == reason for u in unclear):
        return
    entry: dict[str, Any] = {"about": about, "quote": quote, "reason": reason}
    if amount is not None:
        entry["amount"] = amount
    unclear.append(entry)


def _unpriced(text: str, span: tuple[int, int], part: str) -> Optional[tuple[str, str, str]]:
    """(kind, label, quote) of a garage, a cave or a local that `part` of a
    clause says rented without giving its rent; None for anything else."""
    k = _kind(part)
    if k is None or k[0] == "logement" or not _LET.search(part):
        return None
    kind, label, count = k
    return kind, label if count == 1 else f"{count} {label}", _quote(text, span)


_PLURALS = {"locaux": "local", "bureaux": "bureau", "boxes": "box"}


def _singular(label: str) -> str:
    """« places de parking » → « place de parking », « locaux » → « local »;
    « T2bis » and « box » stay as they are."""
    return " ".join(_PLURALS.get(w, w[:-1] if w.endswith("s") and w.islower() else w)
                    for w in label.split())


def _attach_charges(lot: _Lot, a: _Amount, gap: str) -> None:
    lot.charges = a.value
    # « 625 € CC dont 40 € de charges » : the charges are inside the rent.
    if _INCLUDED.search(gap) and lot.basis is None:
        lot.basis = "cc"
    elif lot.basis is None:
        lot.basis = "hc"


def _tax(facts: dict[str, Any], a: _Amount, quote: str) -> None:
    if a.period == "mois":
        facts["unclear"].append({"about": "taxe foncière", "quote": quote,
                                 "reason": "taxe foncière donnée par mois : à confirmer"})
        return
    if facts["property_tax_annual"] is None:
        facts["property_tax_annual"] = {"amount": a.value, "quote": quote}
    elif facts["property_tax_annual"]["amount"] != a.value:
        facts["unclear"].append({"about": "taxe foncière", "quote": quote,
                                 "reason": "deux montants de taxe foncière différents"})


def _rent(facts: dict[str, Any], lots: list[_Lot], a: _Amount, gap: str, head: str,
          quote: str, in_clause: int) -> Optional[_Lot]:
    """A rent amount: one lot's rent, or the total of all of them.

    `gap`: the text since the amount before it in the clause (all of `head`,
    the clause up to the amount, for the first one)."""
    kind = _kind(gap)
    yearly = a.period == "an"
    total = (_TOTAL.search(gap) is not None or yearly
             or (kind is None and in_clause == 1 and _PLURAL_RENT.search(gap) is not None))
    monthly = a.value / 12 if yearly else a.value
    if total and (kind is None or kind[0] == "logement" and kind[2] > 1):
        if not (MIN_RENT <= monthly and a.value <= MAX_TOTAL_YEAR):
            return None
        fact = {"monthly": round(monthly, 2), "amount": a.value, "period": a.period or "mois",
                "basis": a.basis, "quote": quote}
        if facts["rent_total"] is None:
            facts["rent_total"] = fact
        elif abs(facts["rent_total"]["monthly"] - fact["monthly"]) > 1:
            facts["unclear"].append({"about": "loyer total", "quote": quote,
                                     "reason": "deux totaux de loyers différents"})
        return None
    if not MIN_RENT <= monthly <= MAX_RENT:
        return None
    k, label, count = kind or ("logement", "logement", 1)
    floor = _last(_FLOOR, head)
    if floor and k == "logement":
        label = f"{label} ({' '.join(floor.group(0).split())})"
    lot = _Lot(k, label, round(monthly, 2), a.value, a.basis, "an" if yearly else "mois", quote,
               count=count, each=a.each)
    if c := _TIMES.search(gap):
        lot.count = _count(c.group(1))
        lot.each = True
    lot.potential = bool(_POTENTIAL.search(gap))
    lots.append(lot)
    return lot


POTENTIAL = "loyer estimé, potentiel ou d'un lot libre : pas un loyer en place"
CC_UNKNOWN = ("loyer charges comprises sans le montant des charges : le loyer hors charges "
              "n'est pas dans l'annonce")
BASIS_UNKNOWN = ("l'annonce ne dit pas si ce loyer est hors charges ou charges comprises : "
                 "compté hors charges, à confirmer")


def _emit(lot: _Lot, unclear: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A lot as the cash-flow takes it (`cashflow.Lot`), split per unit when
    the ad gives a rent « chacun »."""
    if lot.potential:
        _unclear(unclear, lot.label, lot.quote, POTENTIAL, lot.amount)
        return []
    rent: Optional[float] = lot.monthly
    if lot.basis == "cc":
        if lot.charges is not None and lot.charges < lot.monthly:
            # equivalent mutant: `round(…, 3)` too, as both have two decimals at most
            rent = round(lot.monthly - lot.charges, 2)
        else:
            rent = None
            _unclear(unclear, lot.label, lot.quote, CC_UNKNOWN, lot.amount)
    elif lot.basis is None and lot.kind in ("logement", "local"):
        _unclear(unclear, lot.label, lot.quote, BASIS_UNKNOWN, lot.amount)
    base: dict[str, Any] = {"kind": lot.kind, "label": lot.label, "rent_monthly": rent,
            "charges_monthly": lot.charges, "basis": lot.basis, "amount": lot.amount,
            "period": lot.period, "source": "annonce", "quote": lot.quote}
    if lot.count > 1 and lot.each:
        label = _singular(lot.label)
        return [{**base, "label": f"{label} {n}/{lot.count}"} for n in range(1, lot.count + 1)]
    if lot.count > 1:
        base["label"] = f"{lot.count} {lot.label}"
        _unclear(unclear, base["label"], lot.quote,
                 f"{_eur(lot.amount)} pour les {lot.count} ou chacun ? Lu comme le total, "
                 "à confirmer", lot.amount)
    elif lot.each and _singular(lot.label) != lot.label:
        # « places de parking louées 40 € l'unité »: how many is not said.
        base["label"] = _singular(lot.label)
        _unclear(unclear, lot.label, lot.quote,
                 f"{_eur(lot.amount)} chacun sans leur nombre : un seul compté, à confirmer",
                 lot.amount)
    return [base]


def _units(facts: dict[str, Any], text: str) -> None:
    seen: dict[int, str] = {}
    for m in _UNITS.finditer(text):
        n = _count(m.group(1))
        if 2 <= n <= 50:
            seen.setdefault(n, _quote(text, _clause_at(text, m.start())))
    if len(seen) == 1:
        (n, quote), = seen.items()
        facts["units"] = {"value": n, "quote": quote}
    elif seen:
        facts["unclear"].append({"about": "nombre de logements",
                                 "quote": " / ".join(dict.fromkeys(seen.values())),
                                 "reason": f"plusieurs nombres de logements : "
                                           f"{', '.join(map(str, sorted(seen)))}"})


def _rented(facts: dict[str, Any], text: str) -> None:
    for pattern, value in ((_RENTED, True), (_FREE, False)):
        m = pattern.search(text)
        if m:
            facts["rented"] = {"value": value, "quote": _quote(text, _clause_at(text, m.start()))}
            return


def _dpe(facts: dict[str, Any], text: str, attributes: Optional[dict[str, Any]],
         dpe: Optional[str]) -> None:
    for key in ("energy_rate", "dpe", "DPE", "classe_energie"):
        v = str((attributes or {}).get(key)).strip().upper()
        if v in DPE_CLASSES:
            facts["dpe"] = {"value": v, "quote": f"{key} : {v}", "origin": "attributs"}
            return
    m = _DPE.search(text)
    if m:
        facts["dpe"] = {"value": m.group(1), "quote": _quote(text, _clause_at(text, m.start())),
                        "origin": "texte"}
    elif dpe and dpe.upper() in DPE_CLASSES:
        facts["dpe"] = {"value": dpe.upper(), "quote": None, "origin": "attributs"}


def _consistency(facts: dict[str, Any]) -> None:
    lots, total, units = facts["lots"], facts["rent_total"], facts["units"]
    rents = [lot["rent_monthly"] for lot in lots]
    if total and lots and None not in rents:
        summed = sum(rents)
        if abs(summed - total["monthly"]) > TOTAL_TOLERANCE * total["monthly"]:
            facts["unclear"].append({
                "about": "loyer total", "quote": total["quote"],
                "reason": f"la somme des loyers par lot ({_eur(summed)} par mois) ne fait pas "
                          f"le total annoncé ({_eur(total['monthly'])} par mois)"})
    homes = sum(1 for lot in lots if lot["kind"] == "logement")
    if units and homes and homes != units["value"]:
        facts["unclear"].append({
            "about": "nombre de logements", "quote": units["quote"],
            "reason": f"{homes} loyer(s) de logement lu(s) pour {units['value']} logements "
                      "annoncés : les autres sont libres ou non chiffrés"})


def _summary(facts: dict[str, Any]) -> str:
    lots = facts["lots"]
    if not lots and not facts["rent_total"]:
        return ("Aucun loyer chiffré dans l'annonce : estime-le (rent_estimate) avec "
                "source « estime », et dis-le.")
    return ("Faits lus dans l'annonce, chacun avec son passage (`quote`). Passe `lots` tels "
            "quels au cash-flow (avec listing_id), complète les lots qui manquent avec "
            "source « estime » ou « utilisateur », et dis chaque point de `unclear` "
            "au lieu de le trancher.")


def _eur(v: float) -> str:
    return f"{v:,.0f} €".replace(",", "\u202f")


# ------------------------------------------------------------------ check

def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(str.maketrans({"’": "'", "‘": "'", "`": "'", "«": '"', "»": '"',
                                   "“": '"', "”": '"'}))
    return " ".join(s.lower().split())


def check_quote(text: str, quote: Optional[str], rent: float,
                charges: Optional[float] = None) -> Optional[str]:
    """Why `quote` cannot back a lot of `rent` € hors charges (and `charges` €
    of charges), or None when it can.

    The quote must be a passage of the ad (an ellipsis « … » may skip a part)
    and hold the lot's amount: the rent hors charges, the rent with its
    charges, or either a year. An amount marked « CC » backs only a rent with
    its charges taken out, and one marked « HC » only the rent itself."""
    if not quote or not quote.strip():
        return "quote manquante : cite le passage de l'annonce qui donne ce loyer"
    said = quote.strip()[:120]
    # equivalent mutant: more characters to strip, capitals, of which `_norm` leaves none
    parts = [p.strip(" .,;:") for p in _norm(quote).split("...")]
    parts = [p for p in parts if p]
    body, at = _norm(text), 0
    for p in parts:
        i = body.find(p, at)
        if i < 0:
            return f"« {said} » ne figure pas dans l'annonce : cite son passage exact"
        at = i + len(p)
    found = [(part, a) for part in parts for a in amounts(part)]
    if not found:
        return f"« {said} » ne contient aucun montant : cite le passage du loyer"
    charges = charges or 0.0
    wanted = {"hc": rent, "cc": rent + charges}
    refusals = []
    for part, a in found:
        # What the amount is (the rent alone, or with its charges), and over
        # how many months: one, or a year, within 50 cents a month.
        hits = {name: months for name, v in wanted.items() for months in (1, 12)
                if abs(a.value - months * v) <= 0.5 * months}
        if not hits:
            continue
        # Any amount of the quote that backs the lot is enough; the reason
        # given is the first one's.
        if _POTENTIAL.search(re.split(r"\d[\d .,]*\s?(?:€|euros?)", part[:a.start])[-1]):
            refusals.append(f"« {said} » donne un loyer estimé ou espéré, pas un loyer en "
                            "place : source « estime »")
        elif a.basis == "cc" and charges == 0:
            refusals.append(f"« {said} » donne un loyer charges comprises : passe le loyer "
                            "hors charges en rent_monthly et les charges en charges_monthly "
                            "(estimées si l'annonce ne les donne pas, et dis-le)")
        elif a.basis == "hc" and "hc" not in hits:
            refusals.append(f"« {said} » donne déjà un loyer hors charges : rent_monthly = "
                            f"{_eur(a.value / hits['cc'])}, sans en retirer de charges")
        else:
            return None
    if refusals:
        return refusals[0]
    total = f" ni {_eur(rent + charges)} charges comprises," if charges else ""
    return (f"aucun montant de « {said} » ne fait {_eur(rent)} par mois"
            f"{total} ni le même chiffre par an : un loyer de l'annonce se recopie lot par "
            "lot, jamais additionné")


def verify_lots(lots: Sequence[Any], listing_id: Optional[str],
                texts: Callable[[list[str]], dict[str, str]]) -> Optional[str]:
    """Why these lots (`cashflow.Lot`) cannot be computed, or None.

    Only the lots said to come from the ad are checked, against that ad's own
    text (`texts`: id → title and description); an estimate or a figure the
    person gave is shown for what it is."""
    read = [(n, lot) for n, lot in enumerate(lots, 1) if lot.source == "annonce"]
    if not read:
        return None
    if not listing_id:
        return (f"lot {read[0][0]} : source « annonce » sans listing_id — passe l'id de "
                "l'annonce, dont le texte vérifie le loyer, ou source « utilisateur » / "
                "« estime »")
    text = texts([listing_id]).get(listing_id)
    if not text:
        return (f"annonce {listing_id} introuvable dans le cache : les lots source « annonce » "
                "ne peuvent pas être vérifiés (reprends l'id de search_cache)")
    for n, lot in read:
        why = check_quote(text, lot.quote, lot.rent_monthly, lot.charges_monthly)
        if why:
            return f"lot {n} ({lot.name}) : {why}"
    return None
