"""What the model read in an ad, held to the ad's own words.

An ad has more turns of phrase than `listing_facts` has patterns: « ancienne
boulangerie avec logement à l'étage » is one home and one shop, « 3 T2 et 1
T3 » four homes. The model understands them; left alone it also counted four
flats in a building of one, with nothing to back them. So each does its part:

- the model gives what the ad sells (`units`, `shops`), its taxe foncière and
  its works, each with `quote`, the exact passage (`SCHEMA`);
- `read` refuses a reading whose passage is not in the ad, does not hold its
  figure, or says what could be made, or was already done;
- `merge` sets it beside the patterns' own reading: where the two disagree, or
  the passage only suggests the count, the cash-flow says it is to confirm.

The sums stay the site's.
"""
from __future__ import annotations

import re
from typing import Any, Optional

from . import listing_facts as lf

MAX_QUOTE = 400
MAX_WORKS = 10
MAX_SAID = 120  # what a refusal repeats of the passage
WORKS = (*(what for what, _ in lf._WORKS), "travaux")

_QUOTED = {"type": "string", "minLength": 1, "maxLength": MAX_QUOTE,
           "description": "le passage exact de l'annonce"}


def _fact(value: dict[str, Any], description: str) -> dict[str, Any]:
    return {"type": "object", "description": description,
            "properties": {"value": value, "quote": _QUOTED}, "required": ["value", "quote"]}


SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": (
        "ta lecture de l'annonce entière (description de listing_facts), obligatoire avec "
        "listing_id : chaque fait avec le passage exact qui le prouve, sinon refusé ; un fait "
        "que l'annonce ne dit pas est absent ({} si elle n'en dit aucun)"),
    "properties": {
        "units": _fact({"type": "integer", "minimum": 1, "maximum": 50},
                       "logements vendus, ceux qui existent (« 3 T2 et 1 T3 » : 4), ni ceux "
                       "qu'on pourrait créer ni ceux de la copropriété"),
        "shops": _fact({"type": "integer", "minimum": 1, "maximum": 50},
                       "locaux commerciaux ou professionnels vendus, même dits autrement "
                       "(« ancienne boulangerie »), pas les commerces du quartier"),
        "property_tax_annual": _fact({"type": "number", "exclusiveMinimum": 0},
                                     "taxe foncière, € par an (donnée par mois : fois 12)"),
        "works": {
            "type": "array", "maxItems": MAX_WORKS,
            "description": "travaux à faire ou à prévoir, un par poste, pas ceux déjà faits",
            "items": {"type": "object", "properties": {
                "what": {"type": "string", "enum": list(WORKS)},
                "quote": _QUOTED,
                "cost": {"type": "number", "exclusiveMinimum": 0,
                         "description": "€, seulement si le passage le donne"},
            }, "required": ["what", "quote"]},
        },
    },
}

ASK = ("lis l'annonce entière (description de listing_facts) et passe reading : units, shops, "
       "property_tax_annual, works, chacun avec sa quote, le passage exact ; {} si elle n'en "
       "dit rien")

# A home named in an ad, with its number when it has one: « 3 beaux appartements »,
# « appartement T4 » (one, not two), « T2 ».
_HOME = re.compile(
    rf"(?:(?<![\w,.]){lf._COUNT}\s+(?:\w+\s+)?)?\b(?:"
    r"(?:appartements?|apparts?|logements?|studios?|duplex|triplex|habitations?|"
    # « maison divisée en deux logements » is two homes, not three.
    r"maisons?(?!\s+(?:\w+\s+){0,3}?(?:divis|compos|compren|transform|am[ée]nag|s[ée]par))|"
    r"g[iî]tes?|lofts?)(?:\s+(?:de\s+)?(?:type\s+)?[tf]\s?\d(?:\s?bis)?)?|[tf]\s?\d(?:\s?bis)?)\b",
    re.I)
# A number that counts something: not an amount, a surface, a term, a room.
_ANY = re.compile(rf"(?<![\w,.]){lf._COUNT}(?!\w|[.,]\d|\s*(?:€|eur|m²|m2|%|ans?\b|mois\b|km\b|"
                  r"mn\b|min|pi[eè]ces?\b|chambres?\b))", re.I)
_OF_WHICH = re.compile(r"\bdont\b")
# The street's shops: « proche commerces », « commerces à pied ».
_STREET = re.compile(r"(?:proches?|proximit[ée]|pr[eè]s|\bpas|minutes?|quartier|entour\w*)\b[^,.;:]{0,40}?"
                     r"\b(?:commerces?|commer[çc]ants?|boutiques?|magasins?)\b|"
                     r"\b(?:commerces?|commer[çc]ants?|boutiques?|magasins?)\b[^,.;:]{0,20}?"
                     r"\b(?:proches?|proximit[ée]|[àa]\s+pied|[àa]\s+deux\s+pas|accessibles?)\b", re.I)
_TAX = re.compile(r"\bfonci[eè]re?s?\b|\bt\.?\s?f\b", re.I)


class Unproved(ValueError):
    """A fact its passage does not back; the message tells the model what to do."""


def _unproved(name: str, passage: str, why: str) -> Unproved:
    return Unproved(f"reading.{name} : « {passage[:MAX_SAID]} » {why}")


def read(text: str, said: Any) -> dict[str, Any]:
    """The model's reading (`SCHEMA`), each fact checked against the ad's
    `text`: the facts of `listing_facts.for_card` it gave, and `doubts`."""
    if not isinstance(said, dict):
        raise Unproved(f"reading : un objet attendu ; {ASK}")
    found: dict[str, Any] = {"doubts": []}
    if said.get("units") is not None:
        n, quote = _count(said["units"], "units")
        lead, passage = _passage(text, quote, "units")
        if not _homes(n, lead, passage):
            found["doubts"].append({"about": "units", "line": (
                f"Nombre de logements à confirmer : l'assistant en compte {n} d'après "
                f"« {quote} ».")})
        found["units"] = {"value": n, "quote": quote, "by": "assistant"}
    if said.get("shops") is not None:
        n, quote = _count(said["shops"], "shops")
        lead, passage = _passage(text, quote, "shops")
        if not _shops(n, lead, passage):
            found["doubts"].append({"about": "shops", "line": (
                f"Nombre de locaux commerciaux à confirmer : l'assistant en compte {n} d'après "
                f"« {quote} ».")})
        found["shops"] = {"value": n, "quote": quote, "by": "assistant"}
    if said.get("property_tax_annual") is not None:
        found["property_tax_annual"] = _tax(text, said["property_tax_annual"])
    works = said.get("works")
    if works is not None:
        if not isinstance(works, list):
            raise Unproved("reading.works : une liste de {what, quote, cost}")
        found["works"] = [_work(text, w) for w in works[:MAX_WORKS]]
    return found


def merge(rules: dict[str, Any], model: dict[str, Any]) -> dict[str, Any]:
    """The ad's facts for the cash-flow: the model's, whose passage was
    checked, else the patterns' (`listing_facts.for_card`). Two readings that
    differ are both said, never settled in silence."""
    doubts = list(model["doubts"])
    out = dict(rules)
    for key, name, show in (
            ("units", "Nombre de logements", str), ("shops", "Nombre de locaux commerciaux", str),
            ("property_tax_annual", "Taxe foncière", lf._eur)):
        mine, theirs = rules[key], model.get(key)
        if theirs is None:
            continue
        out[key] = theirs
        value = "amount" if key == "property_tax_annual" else "value"
        if mine and abs(mine[value] - theirs[value]) >= 1:
            # Said once, with both passages, instead of the reading's own doubt.
            doubts = [d for d in doubts if d["about"] != key]
            doubts.append({"about": key, "line": (
                f"{name} à confirmer, deux lectures de l'annonce : {show(theirs[value])} "
                f"(« {theirs['quote']} ») ou {show(mine[value])} (« {mine['quote']} »).")})
    named = {w["what"] for w in model.get("works", [])}
    # Works both saw are the model's; those only the patterns saw stay, save a
    # bare « travaux » the model has named.
    out["works"] = [*model.get("works", []), *(
        w for w in rules["works"] if w["what"] not in named and not (w["what"] == "travaux" and named))]
    return {**out, "doubts": doubts}


def lines(ad: Optional[dict[str, Any]], building: bool) -> list[dict[str, str]]:
    """What was read in the ad, each with its passage, for the card to show.
    The homes the patterns count are a building's; a flat's ad counts its
    neighbours."""
    if not ad:
        return []
    out = []
    units, shops, tax = ad["units"], ad["shops"], ad["property_tax_annual"]
    if units and (building or units.get("by")):
        n = units["value"]
        out.append({"what": f"{n} logement{'s' if n > 1 else ''}", "quote": units["quote"]})
    if shops:
        n = shops["value"]
        out.append({"what": f"{n} locaux commerciaux" if n > 1 else "1 local commercial",
                    "quote": shops["quote"]})
    if tax:
        out.append({"what": f"taxe foncière {lf._eur(tax['amount'])}/an", "quote": tax["quote"]})
    for w in ad["works"]:
        cost = f" ({lf._eur(w['amount'])})" if w["amount"] else ""
        out.append({"what": f"travaux annoncés{cost}" if w["what"] == "travaux"
                    else f"{w['what']} à prévoir{cost}", "quote": w["quote"]})
    return out


# ------------------------------------------------------------------ the proofs

def _given(fact: Any, name: str) -> tuple[Any, str]:
    if not isinstance(fact, dict):
        raise Unproved(f"reading.{name} : {{value, quote}} attendu")
    quote = fact.get("quote")
    if not isinstance(quote, str) or not quote.strip():
        raise Unproved(f"reading.{name} : quote manquante, cite le passage exact de l'annonce")
    return fact.get("value"), " ".join(quote.split())[:MAX_QUOTE]


def _count(fact: Any, name: str) -> tuple[int, str]:
    value, quote = _given(fact, name)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value // 1 \
            or not 1 <= value <= 50:
        raise Unproved(f"reading.{name} : value entier entre 1 et 50 ; aucun : ne le passe pas")
    return int(value), quote


def _passage(text: str, quote: str, name: str) -> tuple[str, str]:
    """(what the clause says before the passage, the passage), or refused: a
    quote cut after « possibilité de » would hide what it says."""
    parts = lf.passages(text, quote)
    if parts is None:
        raise _unproved(name, quote, "ne figure pas dans l'annonce, cite son passage exact ; "
                                     "ce que l'annonce ne dit pas ne se passe pas")
    head = parts[0]
    opening = " ".join(head.split()[:4])
    for s, e in lf._clauses(text):
        clause = lf._norm(text[s:e])
        at = clause.find(head if head in clause else opening)
        if at >= 0:
            return clause[:at], " ".join(parts)
    return "", " ".join(parts)


def _possible(lead: str, before: str) -> bool:
    """What comes next is a possibility: « possibilité de créer 4 logements »."""
    return lf._COULD.search(lf._TODAY.split(f"{lead} {before}")[-1]) is not None


def _real(pattern: re.Pattern[str], lead: str, passage: str) -> tuple[list[re.Match[str]], bool]:
    """(what the passage names that exists, whether it names only possible ones)."""
    named = list(pattern.finditer(passage))
    real = [m for m in named if not _possible(lead, passage[:m.start()])
            and not lf._COULD_AFTER.match(passage, m.end())]
    return real, bool(named) and not real


def _homes(n: int, lead: str, passage: str) -> bool:
    """Whether the passage counts `n` homes; False, it only suggests them.
    Refused: homes that could be made, or no such number in it."""
    real, only_possible = _real(_HOME, lead, passage)
    if only_possible:
        raise _unproved("units", passage, "dit ce qu'on pourrait y créer, pas ce qui existe ; "
                                          "passe les logements existants, ou retire units")
    for said in (passage, _OF_WHICH.split(passage)[0]):  # « 4 logements dont 1 studio »: 4, not 5
        counts = [lf._count(m.group(1)) if m.group(1) else 1 for m in real if m.end() <= len(said)]
        # The homes named add up to n, or n is said, then detailed (« 4 logements : 3 T2, 1 T3 »).
        if sum(counts) == n or n > 1 and n in counts and sum(counts) == 2 * n:
            return True
    if n == 1 or any(lf._count(m.group(1)) == n for m in [*real, *_ANY.finditer(passage)]
                     if m.group(1)):
        return False
    raise _unproved("units", passage, f"ne dit pas {n} logements ; cite le passage qui les "
                                      "compte, ou retire units")


def _shops(n: int, lead: str, passage: str) -> bool:
    """Whether the passage backs `n` shops. How a shop is said is the model's to
    understand; a possible one, or the street's, is refused."""
    real, only_possible = _real(lf._SHOP, lead, passage)
    if only_possible or not real and _possible(lead, passage):
        raise _unproved("shops", passage, "dit un local possible, pas un local vendu ; "
                                          "retire shops")
    if _STREET.search(f"{lead} {passage}"):
        raise _unproved("shops", passage, "parle des environs, pas d'un local vendu ; "
                                          "retire shops")
    return n == 1 or any(lf._count(m.group(1)) == n for m in _ANY.finditer(passage))


def _tax(text: str, fact: Any) -> dict[str, Any]:
    value, quote = _given(fact, "property_tax_annual")
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not lf.MIN_TAX <= value <= lf.MAX_TAX:
        raise Unproved("reading.property_tax_annual : value en € par an, entre "
                       f"{lf._eur(lf.MIN_TAX)} et {lf._eur(lf.MAX_TAX)}")
    lead, passage = _passage(text, quote, "property_tax_annual")
    if not _TAX.search(f"{lead} {passage}"):
        raise _unproved("property_tax_annual", passage, "ne parle pas de taxe foncière ; cite "
                                                        "son passage")
    sums = [a.value * (12 if a.period == "mois" else 1) for a in lf.amounts(passage)]
    sums += [lf._number(m.group(1)) for m in lf._TAX_BARE.finditer(passage)]
    if not any(abs(s - value) <= 1 for s in sums):
        raise _unproved("property_tax_annual", passage, f"ne contient pas {lf._eur(value)} ; "
                                                        "recopie le montant de l'annonce")
    return {"amount": float(value), "quote": quote, "by": "assistant"}


def _work(text: str, w: Any) -> dict[str, Any]:
    """One work to do. What the passage says done, or not needed, is refused."""
    _, quote = _given(w, "works")
    what = w.get("what")
    if what not in WORKS:
        raise Unproved(f"reading.works : what parmi {', '.join(WORKS)}")
    _, passage = _passage(text, quote, "works")
    due = [_due(piece) for piece in re.split(r",|;|\+|\bet\b", passage)]
    if False in due and True not in due:
        raise _unproved("works", passage, "dit des travaux déjà faits, ou aucun à prévoir ; "
                                          "retire-les")
    cost = w.get("cost")
    if cost is not None and (isinstance(cost, bool) or not isinstance(cost, (int, float))
                             or not any(abs(a.value - cost) <= 1 for a in lf.amounts(passage))):
        raise _unproved("works", passage, "ne contient pas ce montant ; cost absent quand "
                                          "l'annonce ne le donne pas")
    return {"what": what, "amount": float(cost) if cost is not None else None, "quote": quote,
            "by": "assistant"}


def _due(piece: str) -> Optional[bool]:
    """Whether a piece of a passage says works to do; False, done or not needed;
    None, neither: how a defect is said is the model's to understand."""
    todo = lf._TODO.search(piece) or lf._MAYBE_TODO.search(piece)
    if todo:
        return not lf._NONE.search(piece[:todo.end()])
    return False if lf._DONE.search(piece) and not lf._NONE.search(piece) else None
