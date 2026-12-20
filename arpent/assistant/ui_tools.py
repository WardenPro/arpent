"""Tools the model calls to *show* something, answered by the site itself.

`present_price_chart` and `present_chart` draw a chart in the answer: the
first measured by the site on DVF (the model only names the town), the second
from figures the model already got from its tools.

`present_listings` is how the assistant produces the reference capture's card
(« Annonces à Paris — La plus proche de votre demande », « Ouvrir à droite »):
the model picks ids and filters, the front renders them. The ids are checked
against the cache first — a model that invents an id gets told so, and the
card never shows an ad that does not exist.
"""
from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any, Optional

from ..tools.cache_search import MAX_CARDS
from ..tools.cashflow import LOT_KINDS, LOT_SOURCES, MAX_LOTS
from .providers.base import ToolSpec

# The deck scrolls through any number; past this the answer is a search, not a pick.
# The page loads the cards in one request, so the API's own cap is this one.
MAX_IDS = MAX_CARDS
MAX_POINTS = 40
MAX_SERIES = 5

PRESENT_LISTINGS = ToolSpec(
    "present_listings",
    "Affiche à l'utilisateur les annonces dont tu parles (id de search_cache ou search) "
    "en cartes empilées : photos, prix, décote, « Ouvrir à droite ». La première est "
    "celle qu'il voit d'abord : la meilleure (décote, puis adéquation), puis les "
    "suivantes dans l'ordre. Passe les mêmes filtres que la recherche, pour « Voir les "
    "N annonces ». Toujours préférable à un lien.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 80, "description": "ex. « Annonces à Paris »"},
            "subtitle": {"type": "string", "maxLength": 120},
            "listing_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1,
                            "maxItems": MAX_IDS},
            "filters": {"type": "object", "description": "les filtres de search_cache utilisés"},
            "total": {"type": "integer", "minimum": 0},
        },
        "required": ["title", "listing_ids"],
    },
)

PRESENT_PRICE_CHART = ToolSpec(
    "present_price_chart",
    "Graphique du prix médian au m² d'une ville par trimestre, mesuré par le site "
    "sur DVF (ville, département, secteurs). Renvoie les chiffres à citer.",
    {
        "type": "object",
        "properties": {
            "commune": {"type": "string", "maxLength": 80, "description": "nom ou code INSEE"},
            "property_type": {"type": "string", "enum": ["apartment", "house", "all"]},
            "since_year": {"type": "integer", "minimum": 2014},
        },
        "required": ["commune"],
    },
)

PRESENT_CHART = ToolSpec(
    "present_chart",
    "Graphique (barres ou courbe) de chiffres déjà donnés par tes outils, jamais "
    "estimés ; cite la source.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 80},
            "subtitle": {"type": "string", "maxLength": 120},
            "kind": {"type": "string", "enum": ["bar", "line"]},
            "unit": {"type": "string", "maxLength": 12},
            "labels": {"type": "array", "items": {"type": "string", "maxLength": 40},
                       "minItems": 1, "maxItems": MAX_POINTS},
            "series": {
                "type": "array", "minItems": 1, "maxItems": MAX_SERIES,
                "items": {"type": "object", "properties": {
                    "name": {"type": "string", "maxLength": 40},
                    "values": {"type": "array", "items": {"type": ["number", "null"]}},
                }, "required": ["name", "values"]},
            },
            "source": {"type": "string", "maxLength": 80},
        },
        "required": ["title", "kind", "labels", "series", "source"],
    },
)

MAX_RENTALS = 8
_AMOUNT = {"type": "number", "minimum": 0}
# The figures of `rental_cashflow` that belong to one property; the tax and the
# loan terms are the person's, shared by every property of the card.
RENTAL_FIELDS = ("monthly_payment", "down_payment", "co_ownership_annual",
                 "property_tax_annual", "insurance_annual", "management_pct",
                 "maintenance_pct", "vacancy_months", "unpaid_pct", "furniture_cost",
                 "rent_charges_monthly", "units", "works_cost")
PROPERTY_TYPES = ["apartment", "house", "building"]

PRESENT_CASHFLOW = ToolSpec(
    "present_cashflow",
    "Affiche le cash-flow locatif d'un ou plusieurs biens en une carte comparative "
    "(cash-flow mensuel avant et après impôt, détail, rendements, hypothèses). Le site "
    "le calcule lui-même, comme rental_cashflow : passe les mêmes chiffres (prix, loyer "
    "hors charges, et ceux que la personne a donnés), jamais un chiffre inventé. "
    "Un bien loué par lots (immeuble, appartement et son garage) : lots au lieu de "
    "rent_monthly, un lot par loyer, tels que listing_facts les a lus dans l'annonce "
    "(source « annonce » avec sa quote, et le listing_id du bien) ; un lot que l'annonce "
    "ne chiffre pas : source « estime » (rent_estimate) ou « utilisateur ». Une quote "
    "absente de l'annonce, ou qui ne contient pas le montant du lot, est refusée : ne "
    "recopie ni n'additionne jamais les loyers toi-même. "
    "Un seul loyer charges comprises, ou qui additionne des loyers HC et CC : le total en "
    "rent_monthly et les charges qu'il contient en rent_charges_monthly. Plusieurs "
    "logements vendus ensemble (immeuble) : leur nombre en units. Une maison : "
    "property_type house. Des travaux à l'achat (annoncés, ou un DPE F ou G à rénover) : "
    "works_cost, et works_financed false s'ils sont payés comptant. "
    "Taxe foncière non donnée : passe insee (la commune) et surface (m² de tous les "
    "logements), la carte l'estime sur les taux de la commune au lieu d'un mois de loyer. "
    "Un seul appel par réponse, avec tous les biens calculés.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 80,
                      "description": "ex. « Cash-flow des deux F2 de Saint-Étienne-du-Rouvray »"},
            "subtitle": {"type": "string", "maxLength": 120},
            "rentals": {
                "type": "array", "minItems": 1, "maxItems": MAX_RENTALS,
                "items": {"type": "object", "properties": {
                    "label": {"type": "string", "maxLength": 60,
                              "description": "ex. « F2 31 m², rue Danseuse »"},
                    "listing_id": {"type": "string", "description": "id de l'annonce, si c'en est une"},
                    "price": {"type": "number", "exclusiveMinimum": 0},
                    "rent_monthly": {"type": "number", "exclusiveMinimum": 0},
                    "rent_note": {"type": "string", "maxLength": 80,
                                  "description": "d'où vient le loyer (« annonce : 460 € CC »)"},
                    **dict.fromkeys(RENTAL_FIELDS, _AMOUNT),
                    "rent_charges_monthly": {
                        **_AMOUNT, "description": "charges récupérables comprises dans "
                        "rent_monthly (loyer CC, ou somme de loyers HC et CC)"},
                    "units": {"type": "integer", "minimum": 1, "maximum": 50,
                              "description": "nombre de logements d'un immeuble vendu entier"},
                    "property_type": {"type": "string", "enum": PROPERTY_TYPES,
                                      "description": "maison : pas de copropriété, assurance "
                                      "et entretien plus élevés ; building avec units"},
                    "works_cost": {**_AMOUNT, "description": "travaux à l'achat (rénovation, DPE)"},
                    "works_financed": {"type": "boolean",
                                       "description": "travaux dans le prêt (défaut) ou "
                                       "payés comptant"},
                    "insee": {"type": "string", "pattern": "^[0-9][0-9AB][0-9]{3}$",
                              "description": "code INSEE de la commune : taxe foncière "
                              "estimée si property_tax_annual manque"},
                    "surface": {"type": "number", "exclusiveMinimum": 0, "maximum": 5000,
                                "description": "m² habitables, de tous les logements"},
                    "lots": {
                        "type": "array", "minItems": 1, "maxItems": MAX_LOTS,
                        "description": "au lieu de rent_monthly : un loyer par lot",
                        "items": {"type": "object", "properties": {
                            "kind": {"type": "string", "enum": list(LOT_KINDS)},
                            "label": {"type": "string", "maxLength": 60,
                                      "description": "ex. « T2 (RDC) », « garage 1/3 »"},
                            "rent_monthly": {"type": "number", "exclusiveMinimum": 0,
                                             "description": "loyer hors charges du lot"},
                            "charges_monthly": {**_AMOUNT, "description":
                                                "charges récupérables payées en plus"},
                            "source": {"type": "string", "enum": list(LOT_SOURCES)},
                            "quote": {"type": "string", "maxLength": 400, "description":
                                      "source annonce : le passage exact de l'annonce"},
                        }, "required": ["kind", "rent_monthly", "source"]},
                    },
                }, "required": ["label", "price"]},
            },
            "tax_regime": {"type": "string",
                           "enum": ["micro_foncier", "reel", "lmnp_micro", "lmnp_reel"]},
            "tax_bracket_pct": {"type": "integer", "enum": [0, 11, 30, 41, 45]},
            "years": {"type": "integer", "minimum": 5, "maximum": 30},
            "rate_pct": {"type": "number", "minimum": 0, "maximum": 15},
            "new_build": {"type": "boolean"},
        },
        "required": ["title", "rentals"],
    },
)

UI_TOOLS = [PRESENT_LISTINGS, PRESENT_PRICE_CHART, PRESENT_CHART, PRESENT_CASHFLOW]
UI_NAMES = frozenset(t.name for t in UI_TOOLS)

# ids → those that exist in the cache (the API passes a real lookup).
Exists = Callable[[list[str]], set[str]]
# ids → the ad's title and description, to check the rents said to be read there.
Texts = Callable[[list[str]], dict[str, str]]


def _cached_texts(ids: list[str]) -> dict[str, str]:
    from ..tools.cache_search import texts
    try:
        return texts(ids)
    except Exception:  # noqa: BLE001 — no cache: the lots read in an ad cannot be checked
        return {}


def present_listings(args: dict[str, Any], exists: Exists) -> tuple[str, Optional[dict[str, Any]]]:
    """(answer for the model, block for the front or None when refused)."""
    ids = [str(i) for i in args.get("listing_ids") or []][:MAX_IDS]
    title = str(args.get("title") or "").strip()[:80]
    if not ids or not title:
        return _error("title et listing_ids sont obligatoires"), None
    known = exists(ids)
    missing = [i for i in ids if i not in known]
    if missing:
        return _error(f"annonces inconnues : {', '.join(missing[:5])} — reprends les id "
                      "renvoyés par search_cache"), None
    filters = args.get("filters") if isinstance(args.get("filters"), dict) else {}
    unique = list(dict.fromkeys(ids))
    block = {
        "type": "listings", "title": title, "subtitle": str(args.get("subtitle") or "")[:120],
        "listing_ids": unique, "filters": filters,
        "total": max(_int(args.get("total")), len(unique)),
    }
    return json.dumps({"shown": len(unique)}), block


def _int(v: Any) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


History = Callable[..., Optional[dict[str, Any]]]


def _price_history(commune: str, property_type: str = "apartment",
                   since_year: Optional[int] = None) -> Optional[dict[str, Any]]:
    from ..tools.price_history import price_history
    return price_history(commune, property_type, since_year)


def present_price_chart(args: dict[str, Any],
                        history: History = _price_history) -> tuple[str, Optional[dict[str, Any]]]:
    """The site measures the chart; the model gets its last figures back, to quote."""
    commune = str(args.get("commune") or "").strip()[:80]
    if not commune:
        return _error("commune est obligatoire"), None
    kind = args.get("property_type") if args.get("property_type") in ("apartment", "house", "all") \
        else "apartment"
    since = args.get("since_year")
    try:
        block = history(commune, kind, since if isinstance(since, int) else None)
    except Exception:  # noqa: BLE001 — no DVF base here: say so, the answer goes on
        return _error("base DVF indisponible : pas de graphique"), None
    if not block:
        return _error(f"aucune vente DVF trouvée pour « {commune} » : vérifie le nom "
                      "de la commune"), None
    return json.dumps(_summary(block), ensure_ascii=False), block


def _summary(block: dict[str, Any]) -> dict[str, Any]:
    """What the chart shows, in a few numbers: the latest value of each line and
    its change since the first quarter it has."""
    out: dict[str, Any] = {"shown": block["title"], "periode": block["subtitle"],
                           "ventes_ville": block.get("sales")}
    lines = []
    for view in block["views"]:
        for s in view["series"]:
            known = [(x, v) for x, v in zip(block["x"], s["values"], strict=True) if v is not None]
            if not known:
                continue
            (x0, v0), (x1, v1) = known[0], known[-1]
            lines.append({"serie": s["name"], "vue": view["label"], "dernier": v1, "au": x1,
                          "evolution_pct": round((v1 - v0) * 100 / v0, 1), "depuis": x0})
    out["courbes"] = lines
    return out


def present_chart(args: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    title = str(args.get("title") or "").strip()[:80]
    source = str(args.get("source") or "").strip()[:80]
    labels = [str(x)[:40] for x in args.get("labels") or []][:MAX_POINTS]
    raw = args.get("series") if isinstance(args.get("series"), list) else []
    if not title or not labels or not raw or not source:
        return _error("title, labels, series et source sont obligatoires"), None
    series = []
    for s in raw[:MAX_SERIES]:
        if not isinstance(s, dict):
            continue
        values = [_number(v) for v in (s.get("values") or [])][:len(labels)]
        if len(values) != len(labels):
            return _error("chaque série a autant de valeurs que labels"), None
        series.append({"name": str(s.get("name") or "")[:40] or "Série", "values": values})
    if not series or all(v is None for s in series for v in s["values"]):
        return _error("aucune valeur numérique"), None
    kind = "line" if args.get("kind") == "line" else "bar"
    block = {"type": "chart", "kind": kind, "title": title,
             "subtitle": str(args.get("subtitle") or "")[:120],
             "unit": str(args.get("unit") or "")[:12], "x": labels,
             "views": [{"label": "", "series": series}], "source": source}
    return json.dumps({"shown": title}, ensure_ascii=False), block


def _number(v: Any) -> Optional[float]:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if v == v and abs(v) < 1e12 else None  # NaN and absurd values out


def present_cashflow(args: dict[str, Any], exists: Exists,
                     texts: Texts = _cached_texts) -> tuple[str, Optional[dict[str, Any]]]:
    """The site does the sums (`tools.cashflow`): the card never shows a figure
    the model computed, and its ads are checked like `present_listings`'."""
    from ..tools import borrowing, cashflow
    title = str(args.get("title") or "").strip()[:80]
    raw = args.get("rentals")
    rentals = [r for r in raw[:MAX_RENTALS] if isinstance(r, dict)] if isinstance(raw, list) else []
    if not title or not rentals:
        return _error("title et rentals sont obligatoires"), None
    ids = [str(r["listing_id"]) for r in rentals if r.get("listing_id")]
    known = exists(ids) if ids else set()  # one lookup, none for figures alone
    missing = [i for i in ids if i not in known]
    if missing:
        return _error(f"annonces inconnues : {', '.join(missing[:5])} — reprends les id "
                      "renvoyés par search_cache, ou ne passe pas listing_id"), None
    try:
        tax = cashflow.Tax(args.get("tax_regime"), args.get("tax_bracket_pct"))
        terms = borrowing.LoanTerms(int(args.get("years") or 25), _number(args.get("rate_pct")),
                                    new_build=args.get("new_build") is True)
        items = [_rental(r, n, tax, terms, texts) for n, r in enumerate(rentals, 1)]
    except _Refused as e:
        return _error(str(e)), None
    except (ValueError, TypeError) as e:
        return _error(f"chiffres invalides : {e}"), None
    # What every property shares is said once, under the card; the rest per property.
    common = _shared(items, "assumptions")
    warnings = _shared(items, "warnings")
    answer = {"shown": title, "biens": [
        {"bien": i["label"], "resume": i.pop("summary"), "rendements": i["yields"],
         "alertes": i["warnings"]} for i in items],
        "hypotheses": common, "alertes": warnings, "consigne": (
            "La carte montre tous ces chiffres : ne les répète pas en liste. Dans le texte, "
            "ton avis, le bien à retenir et les chiffres réels à obtenir.")}
    block = {"type": "cashflow", "title": title,
             "subtitle": str(args.get("subtitle") or "")[:120],
             "regime": cashflow.REGIMES[items[0]["tax_regime"]],
             "items": items, "assumptions": common, "warnings": warnings}
    return json.dumps(answer, ensure_ascii=False), block  # equivalent mutant: ensure_ascii=None is as falsy as False


def _shared(items: list[dict[str, Any]], key: str) -> list[str]:
    """The lines every property has, taken out of each: said once, under the card."""
    common = [a for a in items[0][key] if all(a in i[key] for i in items)]
    for i in items:
        i[key] = [a for a in i[key] if a not in common]
    return common


class _Refused(ValueError):
    """Lots the ad does not back: said as they are, not as « chiffres invalides »."""


def _rental(r: dict[str, Any], n: int, tax: Any, terms: Any,
            texts: Texts = _cached_texts) -> dict[str, Any]:
    from ..listing_facts import verify_lots
    from ..tools import cashflow
    price, rent = _number(r.get("price")), _number(r.get("rent_monthly"))
    lots = r.get("lots")
    if price is None or (rent is None) == (lots is None):
        raise ValueError(f"bien {n} : price, et rent_monthly ou lots (l'un des deux) sont "
                         "obligatoires")
    given: dict[str, Any] = {f: v for f in RENTAL_FIELDS if (v := _number(r.get(f))) is not None}
    loan = {f: given.pop(f, None) for f in ("down_payment", "monthly_payment")}
    kind = r.get("property_type") if r.get("property_type") in PROPERTY_TYPES else None
    listing_id = str(r["listing_id"]) if r.get("listing_id") else None
    if rent is not None:
        home = cashflow.Rental(price, rent, **given, property_type=kind)
    else:
        try:
            parsed = cashflow.lots_from(lots)
        except ValueError as e:
            raise ValueError(f"bien {n}, {e}") from None
        why = verify_lots(parsed, listing_id, texts)
        if why:
            raise _Refused(f"bien {n}, {why}")
        home = cashflow.Rental.from_lots(price, parsed, **given, property_type=kind)
    out = cashflow.rental_cashflow(home, tax, terms, loan["down_payment"],
                                   loan["monthly_payment"],
                                   works_financed=r.get("works_financed") is not False,
                                   property_tax_estimate=_property_tax(r, home))
    return {
        "label": str(r.get("label") or "").strip()[:60] or f"Bien {n}",
        "listing_id": listing_id,
        **({"lots": out["lots"]} if "lots" in out else {}),
        "price": round(price), "rent_note": str(r.get("rent_note") or "").strip()[:80],
        "monthly": out["monthly"],
        "annual": {k: out["annual"][k] for k in
                   ("cashflow_before_tax", "cashflow_after_tax", "income_tax")},
        "owner_costs_detail": out["annual"]["owner_costs_detail"],
        "loan": out["loan"], "yields": out["yields"], "tax_regime": out["tax_regime"],
        "regimes": out["regimes"],
        **({"works": out["works"]} if "works" in out else {}),
        "summary": out["summary"], "assumptions": out["assumptions"],
        "warnings": out["warnings"],
        "property_tax_estimate": out.get("property_tax_estimate"),
    }


def _property_tax(r: dict[str, Any], home: Any) -> Optional[dict[str, Any]]:
    """The commune's estimate, when the model gave the commune and no tax."""
    insee = r.get("insee")
    if home.property_tax_annual is not None or not isinstance(insee, str) or not insee.strip():
        return None
    from .. import property_tax
    return property_tax.for_cashflow(insee.strip(), _number(r.get("surface")), home.units)


def handle(name: str, args: dict[str, Any], exists: Exists,
           history: History = _price_history,
           texts: Texts = _cached_texts) -> tuple[str, Optional[dict[str, Any]]]:
    if name == "present_listings":
        return present_listings(args, exists)
    if name == "present_price_chart":
        return present_price_chart(args, history)
    if name == "present_chart":
        return present_chart(args)
    if name == "present_cashflow":
        return present_cashflow(args, exists, texts)
    return _error(f"outil d'interface inconnu : {name}"), None


def _error(msg: str) -> str:
    return json.dumps({"error": msg}, ensure_ascii=False)


# Where a model that forgot present_listings still names an ad: a link to it.
# Leboncoin ends its URLs with the ad's number, the site with /annonces/<id>.
_URL = re.compile(r"https?://[^\s)\]>\"'<]+")
_SITE_LINK = re.compile(r"(?<![\w.])/annonces/([A-Za-z0-9_-]+)")
_TAIL = re.compile(r"/([A-Za-z0-9_-]+?)(?:\.html?)?/?(?:[?#].*)?$")


RECAP_HEAD = "[Cartes affichées par le site sous cette réponse, que l'utilisateur a sous les yeux :"


def recap(blocks: Any) -> str:
    """The cards shown under an earlier answer, in a few lines with their figures.

    Replayed with that answer (`service.to_message`): the tool result that made a
    card is masked once its turn is over (`compact.STUB_OVER`), and the answer's
    text leaves the figures to the card, so without this the model no longer
    knows what the person has in front of them (« aucun cash-flow calculé »
    under its own cash-flow card). '' when there is no card."""
    lines = [line for b in (blocks if isinstance(blocks, list) else [])
             if isinstance(b, dict) and (line := _card_line(b))]
    return "\n".join([RECAP_HEAD, *lines]) + "]" if lines else ""


def _card_line(b: dict[str, Any]) -> str:
    title = str(b.get("title") or "")
    kind = b.get("type")
    if kind == "listings":
        return f"- Annonces « {title} » : {', '.join(str(i) for i in b.get('listing_ids') or [])}"
    if kind == "cashflow":
        items = [i for i in b.get("items") or [] if isinstance(i, dict)]
        return "\n".join([f"- Cash-flow « {title} » ({b.get('regime') or ''}), "
                          "calculé par le site :", *map(_cashflow_line, items)])
    # A chart (present_chart, present_price_chart): its figures came back to the
    # model in a short result, never masked; the title says it was shown.
    return f"- Graphique « {title} »" if kind == "chart" else ""


def _cashflow_line(i: dict[str, Any]) -> str:
    m, y = i.get("monthly") or {}, i.get("yields") or {}
    ad = f" (annonce {i['listing_id']})" if i.get("listing_id") else ""
    return (f"  - {i.get('label')}{ad} : prix {i.get('price')} €, loyer {m.get('rent')} €/mois ; "
            f"cash-flow {m.get('cashflow_after_tax')} €/mois après impôt "
            f"({m.get('cashflow_before_tax')} € avant impôt, impôt {m.get('income_tax')} €, "
            f"crédit {m.get('loan_payment')} €) ; rendement brut {y.get('gross_pct')} %, "
            f"net {y.get('net_pct')} %, après impôt {y.get('net_after_tax_pct')} %"
            f"{_works_line(i.get('works'))}{_regimes_line(i.get('regimes'))}"
            f"{_lots_line(i.get('lots'))}")


def _works_line(works: Any) -> str:
    """« ; travaux 20000 € financés par le prêt » — none on a card without works."""
    if not isinstance(works, dict):
        return ""
    paid = "financés par le prêt" if works.get("financed", True) else "payés comptant"
    return f" ; travaux {works.get('cost')} € {paid}"


def _lots_line(lots: Any) -> str:
    """« ; loyers par lot : T2 300 € (annonce), T3 585 € (estime) » — what the
    rent was made of, so a later turn does not add the rents again."""
    shown = [f"{lot.get('label')} {lot.get('rent_monthly')} € ({lot.get('source')})"
             for lot in lots or [] if isinstance(lot, dict)]
    return f" ; loyers par lot : {', '.join(shown)}" if shown else ""


def _regimes_line(regimes: Any) -> str:
    """« ; après impôt selon le régime : nu micro −87 €, … » — a card stored
    before the comparison existed has none, and says nothing."""
    shown = [f"{r.get('short')} {r.get('cashflow_after_tax')} €"
             + ("" if r.get("available", True) else " (impossible ici)")
             for r in regimes or [] if isinstance(r, dict)]
    return f" ; après impôt selon le régime : {', '.join(shown)}" if shown else ""


def ids_in_text(text: str) -> list[str]:
    """Candidate ad ids linked from `text`, in the order they appear. Candidates
    only: `auto_block` keeps those the cache knows."""
    found: list[tuple[int, str]] = [(m.start(), m.group(1)) for m in _SITE_LINK.finditer(text)]
    for m in _URL.finditer(text):
        tail = _TAIL.search(m.group(0))
        if tail:
            found.append((m.start(), tail.group(1)))
    return list(dict.fromkeys(i for _, i in sorted(found)))


def auto_block(text: str, presented: list[str], exists: Exists) -> Optional[dict[str, Any]]:
    """The card a turn should have shown: the ads its answer links to, then those
    the consulted specialists presented — so an ad is never only a link
    (`loop.run`, when the model did not call present_listings itself)."""
    ids = list(dict.fromkeys([*ids_in_text(text), *presented]))[:2 * MAX_IDS]
    if not ids:
        return None
    try:
        known = exists(ids)
    except Exception:  # noqa: BLE001 — no cache, no card: the answer stands as written
        return None
    kept = [i for i in ids if i in known][:MAX_IDS]
    if not kept:
        return None
    return {"type": "listings", "title": "Les annonces de cette réponse", "subtitle": "",
            "listing_ids": kept, "filters": {}, "total": len(kept)}
