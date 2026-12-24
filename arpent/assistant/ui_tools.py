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
from collections.abc import Callable, Sequence
from typing import Any, Optional

from .. import ad_reading
from ..ad_reading import SCHEMA as READING
from ..listing_facts import for_card
from ..tools.cache_search import MAX_CARDS
from ..tools.cashflow import LOT_KINDS, LOT_SOURCES, MAX_LOTS
from . import actions, comparison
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
                 "rent_charges_monthly", "units", "works_cost", "furnished_premium_pct")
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
    "logements vendus ensemble (immeuble) : leur nombre en units, celui que l'annonce ou la "
    "personne donne, jamais déduit des pièces, de la surface ou de ce qu'on pourrait y créer ; "
    "inconnu : property_type building sans units. Un local commercial n'est pas un logement : "
    "un lot kind local. Une maison : "
    "property_type house. Des travaux à l'achat (annoncés, ou un DPE F ou G à rénover) : "
    "works_cost, et works_financed false s'ils sont payés comptant. "
    "Loyer d'un meublé ou d'un non meublé, quand tu le sais (l'annonce, listing_facts, la "
    "personne) : furnished true ou false ; les régimes de l'autre état sont alors comparés "
    "avec un loyer ajusté de la prime du meublé, le loyer donné ne change pas. Inconnu : ne "
    "le devine pas. "
    "Passe toujours le listing_id d'une annonce, et reading : ce que TU as lu dans son texte "
    "entier (logements, locaux, taxe foncière, travaux), chaque fait avec le passage exact qui "
    "le prouve. Le site vérifie le passage, reprend ces chiffres et signale ce que le calcul "
    "oublie ; un fait sans preuve est refusé, un fait absent de l'annonce ne se passe pas. "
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
                    "reading": READING,
                    "price": {"type": "number", "exclusiveMinimum": 0},
                    "rent_monthly": {"type": "number", "exclusiveMinimum": 0},
                    "rent_note": {"type": "string", "maxLength": 80,
                                  "description": "d'où vient le loyer (« annonce : 460 € CC »)"},
                    **dict.fromkeys(RENTAL_FIELDS, _AMOUNT),
                    "rent_charges_monthly": {
                        **_AMOUNT, "description": "charges récupérables comprises dans "
                        "rent_monthly (loyer CC, ou somme de loyers HC et CC)"},
                    "units": {"type": "integer", "minimum": 1, "maximum": 50,
                              "description": "nombre de logements d'un immeuble vendu entier, "
                              "dit par l'annonce ou la personne ; sinon absent"},
                    "property_type": {"type": "string", "enum": PROPERTY_TYPES,
                                      "description": "maison : pas de copropriété, assurance "
                                      "et entretien plus élevés ; building : immeuble entier"},
                    "furnished": {"type": "boolean",
                                  "description": "état auquel correspond le loyer : true "
                                  "meublé, false non meublé, absent si inconnu"},
                    "furnished_premium_pct": {
                        **_AMOUNT, "maximum": 100, "description": "prime du meublé en %, "
                        "celle de rent_estimate (premium.pct) ; par défaut celle de la "
                        "commune (insee), sinon la moyenne nationale"},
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

# The search form: what a search needs, asked in a card the person fills in
# rather than in a list of questions. Its answer comes back as their next
# message (`criteria_note`), checked by the API with the same bounds
# (`api.schemas.SearchCriteria`, kept equal by a test).
TRANSACTIONS = ("buy", "rent")
SEARCH_PROPERTY_TYPES = ("apartment", "house", "land", "building", "parking")
GOALS = ("main_residence", "rental_investment")
# What no one lives in: no rooms to count, nothing to furnish.
_BARE = {"land", "parking"}
# The fields of the card, in the order it shows them. `place` comes with its
# radius (`radius_km`), a value of the place and not a field of its own.
FORM_FIELDS = ("transaction", "property_type", "place", "budget_max", "surface_min",
               "rooms_min", "furnished", "goal", "notes")
FORM_VALUES = ("transaction", "property_type", "place", "radius_km", "budget_max",
               "surface_min", "rooms_min", "furnished", "goal", "notes")
MAX_PLACE = 80
MAX_NOTES = 300
MAX_RADIUS_KM = 100
MAX_BUDGET = 50_000_000
MAX_SURFACE = 100_000
MAX_ROOMS = 20
_ENUMS: dict[str, tuple[str, ...]] = {
    "transaction": TRANSACTIONS, "property_type": SEARCH_PROPERTY_TYPES, "goal": GOALS}
# (lowest, highest, whole number): `radius_km` 0 is the town alone.
_BOUNDS: dict[str, tuple[float, float, bool]] = {
    "radius_km": (0, MAX_RADIUS_KM, True), "budget_max": (1, MAX_BUDGET, False),
    "surface_min": (1, MAX_SURFACE, False), "rooms_min": (1, MAX_ROOMS, True)}
_TEXTS = {"place": MAX_PLACE, "notes": MAX_NOTES}

PRESENT_SEARCH_FORM = ToolSpec(
    "present_search_form",
    "Affiche une carte de recherche que la personne remplit, quand sa demande de bien "
    "ne dit pas où chercher ou avec quel budget (prix ou loyer max). `fields` : ce "
    "qui manque, à demander ; `values` : ce qu'elle a déjà dit, prérempli. Sa réponse "
    "arrive comme son prochain message, avec les critères en JSON : transaction buy → "
    "search_cache kind for_sale, rent → for_rent ; budget_max → price_max (loyer par mois "
    "en location) ; place → city, ou geocode puis near + radius_km ; building → "
    "property_type immeuble ; furnished → furnished (true meublé, false non meublé, absent "
    "= tout). Place inclut le rayon. Pour un appartement ou une maison, la carte propose "
    "aussi un minimum de pièces ; pour une location, meublé ou non. Après l'appel, une phrase courte et aucun "
    "autre outil.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 80,
                      "description": "ex. « Votre recherche d'appartement »"},
            "subtitle": {"type": "string", "maxLength": 120},
            "fields": {"type": "array", "minItems": 1, "maxItems": len(FORM_FIELDS),
                       "items": {"type": "string", "enum": list(FORM_FIELDS)},
                       "description": "les critères à demander ; place inclut le rayon"},
            "values": {
                "type": "object", "additionalProperties": False,
                "description": "ce que la personne a déjà dit",
                "properties": {
                    "transaction": {"type": "string", "enum": list(TRANSACTIONS)},
                    "property_type": {"type": "string", "enum": list(SEARCH_PROPERTY_TYPES)},
                    "place": {"type": "string", "maxLength": MAX_PLACE,
                              "description": "commune, département ou zone"},
                    "radius_km": {"type": "integer", "minimum": 0, "maximum": MAX_RADIUS_KM},
                    "budget_max": {"type": "number", "minimum": 1, "maximum": MAX_BUDGET,
                                   "description": "prix max, ou loyer max par mois"},
                    "surface_min": {"type": "number", "minimum": 1, "maximum": MAX_SURFACE},
                    "rooms_min": {"type": "integer", "minimum": 1, "maximum": MAX_ROOMS},
                    "furnished": {"type": "boolean",
                                  "description": "location seulement : true meublé, false non "
                                                 "meublé ; absent si la personne ne l'a pas dit"},
                    "goal": {"type": "string", "enum": list(GOALS)},
                    "notes": {"type": "string", "maxLength": MAX_NOTES,
                              "description": "critères libres (balcon, proche gare…)"},
                },
            },
        },
        "required": ["fields"],
    },
)

UI_TOOLS = [PRESENT_LISTINGS, PRESENT_PRICE_CHART, PRESENT_CHART, PRESENT_CASHFLOW]
# Offered apart: the search form only where a person answers (`loop.Turn.form`), the
# comparison only where a person reads (`loop.Turn.check`).
UI_NAMES = frozenset(t.name for t in [*UI_TOOLS, PRESENT_SEARCH_FORM, comparison.COMPARE_LISTINGS])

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


def _cached_cut(ids: list[str]) -> set[str]:
    from ..tools.cache_search import cut_short
    try:
        return cut_short(ids)
    except Exception:  # noqa: BLE001 — no cache: no text either, which is said already
        return set()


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


def present_cashflow(args: dict[str, Any], exists: Exists, texts: Texts = _cached_texts,
                     cut: Exists = _cached_cut) -> tuple[str, Optional[dict[str, Any]]]:
    """The site does the sums (`tools.cashflow`): the card never shows a figure
    the model computed, and its ads are checked like `present_listings`'."""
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
    # Kept in the card as the model gave them: the card is computed again from
    # them when the person changes a figure (`edit_cashflow`).
    terms = {k: v for k in TERMS if (v := args.get(k)) is not None}
    entries: list[dict[str, Any]] = [{"label": str(r.get("label") or "").strip()[:60] or f"Bien {n}",
                "listing_id": str(r["listing_id"]) if r.get("listing_id") else None,
                "rent_note": str(r.get("rent_note") or "").strip()[:80],
                "inputs": _inputs(r)}
               for n, r in enumerate(rentals, 1)]
    ads = texts(ids) if ids else {}
    partial = cut(ids) if ids else set()
    try:
        # equivalent mutant: one entry per rental, made from that same list
        for n, (e, r) in enumerate(zip(entries, rentals, strict=True), 1):
            if ad := ads.get(str(e["listing_id"])):
                e["ad"] = _ad(ad, r.get("reading"), n)
                if e["listing_id"] in partial:
                    e["ad"]["partial"] = True
        block, summaries = cashflow_block(title, str(args.get("subtitle") or "")[:120],
                                          terms, entries, lambda ids: ads)
    except _Refused as e:
        return _error(str(e)), None
    except (ValueError, TypeError) as e:
        return _error(f"chiffres invalides : {e}"), None
    answer = {"shown": title, "biens": [
        {"bien": i["label"], "resume": s, "rendements": i["yields"],
         "alertes": [*i.get("checks", []), *i["warnings"]]}
        # equivalent mutant: one summary per item, popped from that same list
        for i, s in zip(block["items"], summaries, strict=True)],
        "hypotheses": block["assumptions"], "alertes": block["warnings"], "consigne": (
            "La carte montre ce qu'il reste par mois, et tout le calcul derrière « Détails » : "
            "n'en recopie pas les chiffres. Dans le texte, en deux ou trois phrases simples : "
            "ton avis, le bien à retenir et ce qu'il faut encore obtenir.")}
    return json.dumps(answer, ensure_ascii=False), block  # equivalent mutant: ensure_ascii=None is as falsy as False


# The loan and tax terms: the person's, given once for the whole card by the
# model, and per property when the person changes them on the card.
TERMS = ("tax_regime", "tax_bracket_pct", "years", "rate_pct", "new_build")
# One property's own figures: amounts, then the type, the works' financing,
# the commune of the taxe foncière and the lots, each kept as the model gave it.
OWN_AMOUNTS = ("price", "rent_monthly", *RENTAL_FIELDS, "surface")
OWN_FIGURES = (*OWN_AMOUNTS, "property_type", "furnished", "works_financed", "insee", "lots")
# Every figure of one property's calculation, as the card's form and the
# recap name them; `{}` is the figure, written as `_figure` says.
FIGURES: dict[str, tuple[str, str]] = {
    "price": ("prix", "{} €"), "rent_monthly": ("loyer", "{} €/mois"),
    "rent_charges_monthly": ("charges comprises dans le loyer", "{} €/mois"),
    "lots": ("loyers par lot", "{}"),
    "units": ("logements", "{}"), "property_type": ("type de bien", "{}"),
    "furnished": ("état du logement", "{}"),
    "furnished_premium_pct": ("prime du meublé", "{} %"),
    "surface": ("surface", "{} m²"), "insee": ("commune (code INSEE)", "{}"),
    "works_cost": ("travaux", "{} €"),
    "works_financed": ("travaux financés par le prêt", "{}"),
    "property_tax_annual": ("taxe foncière", "{} €/an"),
    "co_ownership_annual": ("copropriété non récupérable", "{} €/an"),
    "insurance_annual": ("assurance", "{} €/an"),
    "maintenance_pct": ("entretien", "{} % des loyers"),
    "management_pct": ("gestion", "{} % des loyers"),
    "vacancy_months": ("vacance", "{} mois par an"), "unpaid_pct": ("impayés", "{} % des loyers"),
    "furniture_cost": ("mobilier", "{} €"), "down_payment": ("apport", "{} €"),
    "monthly_payment": ("mensualité", "{} €/mois"), "tax_regime": ("régime fiscal", "{}"),
    "tax_bracket_pct": ("tranche d'imposition", "{} %"), "years": ("durée", "{} ans"),
    "rate_pct": ("taux", "{} %"), "new_build": ("logement neuf", "{}"),
}
KINDS = {"apartment": "appartement", "house": "maison", "building": "immeuble"}
# The figures a property let by lots takes from them, when not given.
_FROM_LOTS = ("rent_monthly", "rent_charges_monthly", "units")


class NotEditable(Exception):
    """A card stored before its figures were kept with it: it can only be shown."""


class _Refused(ValueError):
    """Lots the ad does not back: said as they are, not as « chiffres invalides »."""


def _ad(text: str, reading: Any, n: int) -> dict[str, Any]:
    """What the ad of property `n` says: the model's `reading`, checked against
    its text, beside the site's own."""
    if reading is None:
        raise _Refused(f"bien {n} : reading manquant ; {ad_reading.ASK}")
    try:
        return ad_reading.merge(for_card(text), ad_reading.read(text, reading))
    except ad_reading.Unproved as e:
        raise _Refused(f"bien {n}, {e}") from None


def _inputs(r: dict[str, Any]) -> dict[str, Any]:
    """One property's figures, as the model gave them and the card keeps them."""
    kept: dict[str, Any] = {f: v for f in OWN_AMOUNTS if (v := _number(r.get(f))) is not None}
    if r.get("property_type") in PROPERTY_TYPES:
        kept["property_type"] = r["property_type"]
    for flag in ("works_financed", "furnished"):
        if isinstance(r.get(flag), bool):
            kept[flag] = r[flag]
    insee = r.get("insee")
    if isinstance(insee, str) and insee.strip():
        kept["insee"] = insee.strip()
    if r.get("lots") is not None:
        kept["lots"] = r["lots"]
    return kept


def calculate(figures: dict[str, Any], n: int = 1, *, listing_id: Optional[str] = None,
              texts: Optional[Texts] = None,
              checked: Optional[tuple[Any, ...]] = None,
              ad: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """`rental_cashflow` on one property's figures (`FIGURES`), as the card and
    the API pass them: a figure left out is the calculator's stated default.

    The lots: with `texts`, those said read in the ad are verified against
    `listing_id`'s text (the model's figures, when the card is made). With
    `checked`, they are the person's (`_own_lots`). With neither, they are
    taken as the card stored them, verified when it was made.

    `ad`: what the ad says (`listing_facts.for_card`): its taxe foncière, and
    the dwellings and shops of a building, stand for those not given."""
    from ..listing_facts import from_ad
    from ..tools import borrowing, cashflow
    price, rent = _number(figures.get("price")), _number(figures.get("rent_monthly"))
    lots = figures.get("lots")
    if price is None or (rent is None) == (lots is None):
        raise ValueError(f"bien {n} : price, et rent_monthly ou lots (l'un des deux) sont "
                         "obligatoires")
    given: dict[str, Any] = {f: v for f in RENTAL_FIELDS
                             if (v := _number(figures.get(f))) is not None}
    loan = {f: given.pop(f, None) for f in ("down_payment", "monthly_payment")}
    # An unknown type is the calculator's to refuse (`_inputs` and the API keep none).
    kind = figures.get("property_type")
    furnished = figures.get("furnished")
    if furnished is not None and not isinstance(furnished, bool):
        raise ValueError("furnished : true (meublé), false (non meublé) ou absent")
    given.update(property_type=kind, furnished=furnished)
    if rent is not None:
        given.update(from_ad(ad, given))
        home = cashflow.Rental(price, rent, **given)
    else:
        home = cashflow.Rental.from_lots(price, _lots(lots, n, listing_id, texts, checked),
                                         **given)
    tax = cashflow.Tax(figures.get("tax_regime"), figures.get("tax_bracket_pct"))
    terms = borrowing.LoanTerms(int(figures.get("years") or 25), _number(figures.get("rate_pct")),
                                new_build=figures.get("new_build") is True)
    financed = figures.get("works_financed") is not False
    ad_tax = (ad or {}).get("property_tax_annual")
    out = cashflow.rental_cashflow(home, tax, terms, loan["down_payment"],
                                   loan["monthly_payment"], works_financed=financed,
                                   property_tax_estimate=(None if ad_tax else
                                                          _property_tax(figures, home)),
                                   furnished_premium=_local_premium(figures, home),
                                   property_tax_ad=ad_tax)
    # Every figure the sums ran on, the defaults included: what the form shows.
    insee = figures.get("insee")
    out["figures"] = {
        **out["figures"], "price": price, "rent_monthly": home.rent_monthly,
        "rent_charges_monthly": home.rent_charges_monthly or 0.0, "lots": out.get("lots"),
        # A building whose dwellings nobody counted has no number of them.
        "units": None if home.building and not home.units else home.dwellings,
        "property_type": home.kind,
        "surface": _number(figures.get("surface")),
        "insee": insee.strip() if isinstance(insee, str) and insee.strip() else None,
        "works_cost": home.works_cost, "works_financed": financed,
        "furniture_cost": home.furniture_cost,
        "monthly_payment": out["loan"]["monthly_payment"], "tax_regime": out["tax_regime"],
        "years": terms.years, "rate_pct": out["loan"]["rate_pct"], "new_build": terms.new_build}
    return out


def _lots(raw: Any, n: int, listing_id: Optional[str], texts: Optional[Texts],
          checked: Optional[tuple[Any, ...]]) -> tuple[Any, ...]:
    from ..listing_facts import verify_lots
    from ..tools import cashflow
    if checked is not None and isinstance(raw, list):
        # The person's lots carry no source: theirs, unless `_own_lots` finds one
        # checked. A lot that is no object is refused by `{**lot}` (TypeError).
        raw = [{**lot, "source": "utilisateur", "quote": None} for lot in raw]
    try:
        lots = cashflow.lots_from(raw)
    except ValueError as e:
        raise ValueError(f"bien {n}, {e}") from None
    if checked is not None:
        return _own_lots(lots, checked)
    why = verify_lots(lots, listing_id, texts) if texts is not None else None
    if why:
        raise _Refused(f"bien {n}, {why}")
    return lots


def _own_lots(lots: tuple[Any, ...], checked: tuple[Any, ...]) -> tuple[Any, ...]:
    """The lots the person gave: each one theirs (source « utilisateur », no
    quote), save one the same as a lot of the card (`checked`: same kind,
    label, rent and charges), which keeps its source and its quote. A lot read
    in the ad and changed is no longer what the ad says: its quote, checked
    against the old rent, would vouch for a figure it does not contain."""
    left = list(checked)
    out = []
    for lot in lots:
        same = next((c for c in left if _lot_key(c) == _lot_key(lot)), None)
        if same is not None:
            left.remove(same)
        out.append(same or lot)
    return tuple(out)


def _lot_key(lot: Any) -> tuple[str, str, float, float]:
    return lot.kind, lot.name, round(lot.rent_monthly, 2), round(lot.charges_monthly, 2)


def cashflow_block(title: str, subtitle: str, terms: dict[str, Any],
                   entries: list[dict[str, Any]],
                   texts: Optional[Texts] = None) -> tuple[dict[str, Any], list[str]]:
    """The card, and the summary of each property for the model. An entry is a
    property as the card keeps it: `label`, `listing_id`, `rent_note`, the
    model's `inputs` and, when the person changed them, their `edited` figures.
    `texts`: the model's lots are verified against their ad (`calculate`)."""
    from ..tools import cashflow
    items = [_rental(e, n, terms, texts) for n, e in enumerate(entries, 1)]
    summaries = [i.pop("summary") for i in items]
    # What every property shares is said once, under the card; the rest per property.
    common = _shared(items, "assumptions")
    warnings = _shared(items, "warnings")
    chosen = {i["tax_regime"] for i in items}
    regime = (cashflow.REGIMES[items[0]["tax_regime"]] if len(chosen) == 1
              else "régime fiscal propre à chaque bien")
    block = {"type": "cashflow", "title": title, "subtitle": subtitle, "regime": regime,
             "terms": terms, "items": items, "assumptions": common, "warnings": warnings}
    return block, summaries


def edit_cashflow(block: dict[str, Any], item: int,
                  figures: Optional[dict[str, Any]]) -> dict[str, Any]:
    """The card with property `item` computed from the person's `figures`, or
    from the model's again when `figures` is None. Raises LookupError (no such
    property), NotEditable, ValueError (a figure refused)."""
    items = block.get("items") if block.get("type") == "cashflow" else None
    if not isinstance(items, list) or not 0 <= item < len(items):
        raise LookupError("bien introuvable sur cette carte")
    if not all(isinstance(i, dict) and isinstance(i.get("inputs"), dict) for i in items):
        raise NotEditable("carte calculée avant que ses chiffres soient gardés : "
                          "demandez-la de nouveau à l'assistant")
    entries = [{k: i.get(k) for k in ("label", "listing_id", "rent_note", "inputs", "edited", "ad")}
               for i in items]
    entries[item]["edited"] = figures
    terms = block.get("terms")
    found, _ = cashflow_block(str(block.get("title") or ""), str(block.get("subtitle") or ""),
                              terms if isinstance(terms, dict) else {}, entries)
    return found


def _shared(items: list[dict[str, Any]], key: str) -> list[str]:
    """The lines every property has, taken out of each: said once, under the card."""
    common = [a for a in items[0][key] if all(a in i[key] for i in items)]
    for i in items:
        i[key] = [a for a in i[key] if a not in common]
    return common


def _rental(entry: dict[str, Any], n: int, terms: dict[str, Any],
            texts: Optional[Texts] = None) -> dict[str, Any]:
    from ..listing_facts import contradiction, open_points
    from ..tools import cashflow
    theirs = {**terms, **entry["inputs"]}
    ad = entry.get("ad")
    if texts is not None and (why := contradiction(ad, theirs.get("units"), "lots" in theirs,
                                                 theirs.get("property_type"))):
        raise _Refused(f"bien {n}, {why}")
    out = calculate(theirs, n, listing_id=entry["listing_id"], texts=texts, ad=ad)
    mine = entry.get("edited")
    changes: list[str] = []  # equivalent mutant: None is as empty as [] where it is read
    if mine:
        checked = tuple(cashflow.Lot(**lot) for lot in out.get("lots", []))
        own = calculate(mine, n, checked=checked, ad=ad)
        changes = _changes(mine, own, theirs, out)
        # Figures typed back to what the model's were: the model's card again.
        if changes:
            out = own
    # The note says what the model's rent is: nothing of the one the person set.
    same_rent = _same(out["figures"]["rent_monthly"], entry["inputs"].get("rent_monthly"))
    # equivalent mutant: « XXXX » says no « charges comprises » nor « estimé », as an empty note
    note = entry["rent_note"] if same_rent else ""
    points = open_points(ad, out["figures"], rent_note=note)
    to_check = _to_check(points, out.get("lots", []), note)
    said = ad_reading.lines(ad, out["figures"]["property_type"] == "building")
    return {
        "label": entry["label"], "listing_id": entry["listing_id"],
        **({"lots": out["lots"]} if "lots" in out else {}),
        "price": round(out["figures"]["price"]), "rent_note": entry["rent_note"],
        "monthly": out["monthly"],
        "annual": {k: out["annual"][k] for k in
                   ("cashflow_before_tax", "cashflow_after_tax", "income_tax")},
        "owner_costs_detail": out["annual"]["owner_costs_detail"],
        "loan": out["loan"], "yields": out["yields"], "tax_regime": out["tax_regime"],
        "regimes": out["regimes"], "furnished": out["furnished"],
        "furnished_premium": out["furnished_premium"],
        **({"works": out["works"]} if "works" in out else {}),
        "summary": out["summary"], "assumptions": out["assumptions"],
        "warnings": out["warnings"],
        "property_tax_estimate": out.get("property_tax_estimate"),
        **({"ad": ad} if ad else {}), **({"checks": [line for _, line in points]} if points else {}),
        **({"to_check": to_check} if to_check else {}),
        **({"said": said} if said else {}),
        "inputs": entry["inputs"], "figures": out["figures"],
        **({"edited": mine, "changes": changes} if changes else {}),
    }


_ESTIMATED = re.compile(r"\bestim", re.I)


def _to_check(points: Sequence[tuple[str, str]], lots: Sequence[dict[str, Any]],
              rent_note: str) -> list[str]:
    """What to settle first, in a few words each: all the card shows of it
    before « Détails ». A rent nobody pays yet is one of them."""
    short = [s for s, _ in points]
    if any(lot["source"] == "estime" for lot in lots):
        short.append("loyers estimés")
    elif not lots and _ESTIMATED.search(rent_note):
        short.append("loyer estimé")
    return list(dict.fromkeys(short))


FORM_TITLE = "Précisez votre recherche"
FORM_SHOWN = ("La carte est affichée sous ta réponse : termine par une phrase courte qui "
              "invite à la remplir, sans reposer ses questions en texte et sans autre outil. "
              "Le champ place inclut le choix du rayon. "
              "Ses critères arriveront dans le prochain message de la personne.")


def present_search_form(args: dict[str, Any]) -> tuple[str, Optional[dict[str, Any]]]:
    """The fields to ask, those already known prefilled; refused when the request
    can already be searched (a place and a budget), so the card never stands in
    the way of an answer. Without a budget a search is not worth running: « appart
    à Mulhouse » gets the card, the type and the town filled in."""
    raw = args.get("fields")
    asked = [str(f) for f in raw] if isinstance(raw, list) else []
    # The radius is asked with its place: a model naming it alone means the place.
    asked = ["place" if f == "radius_km" else f for f in asked]
    if not asked:
        return _error("fields : au moins un critère à demander"), None
    unknown = [f for f in asked if f not in FORM_FIELDS]
    if unknown:
        return _error(f"critères inconnus : {', '.join(unknown[:5])} — critères possibles : "
                      f"{', '.join(FORM_FIELDS)}"), None
    values = criteria(args.get("values") or {})
    if isinstance(values, str):
        return _error(values), None
    if "place" in values and "budget_max" in values:
        return _error("la demande a déjà une zone et un budget : cherche directement "
                      "(search_cache), sans formulaire"), None
    if values.get("transaction") == "buy" or values.get("property_type") in _BARE:
        # `criteria` dropped the value: the question goes with it.
        asked = [f for f in asked if f != "furnished"]
        if not asked:
            return _error("furnished : seulement pour la location d'un logement"), None
    if all(f in values for f in asked):
        return _error("tout ce que tu demandes est déjà connu : cherche directement"), None
    visible = set(asked) | {"place" if k == "radius_km" else k for k in values}
    if "property_type" in visible or {"place", "budget_max"} <= set(asked):
        visible.update(("transaction", "property_type", "place", "budget_max"))
    if values.get("property_type") in {"apartment", "house"}:
        visible.add("rooms_min")
    if "furnished" in visible or values.get("transaction") == "rent":
        # Asked of a rental only: the card needs the choice that says it is one.
        visible.update(("transaction", "furnished"))
    if values.get("property_type") in _BARE:
        visible.discard("furnished")
        values.pop("rooms_min", None)
        visible.discard("rooms_min")
    fields = [f for f in FORM_FIELDS if f in visible]
    title = str(args.get("title") or "").strip()[:80] or FORM_TITLE
    block = {"type": "search_form", "title": title,
             "subtitle": str(args.get("subtitle") or "").strip()[:120],
             "fields": fields, "values": values}
    answer = {"shown": title, "champs": fields, "consigne": FORM_SHOWN}
    return json.dumps(answer, ensure_ascii=False), block  # equivalent mutant: ensure_ascii=None is as falsy as False


def criteria(values: Any) -> dict[str, Any] | str:
    """Search criteria, checked: the known keys only, within their bounds, the
    empty ones dropped, and `furnished` with them for a purchase, a land or a
    parking space; or why they are refused."""
    if not isinstance(values, dict):
        return "values doit être un objet"
    unknown = [str(k) for k in values if k not in FORM_VALUES]
    if unknown:
        return (f"valeurs inconnues : {', '.join(unknown[:5])} — valeurs possibles : "
                f"{', '.join(FORM_VALUES)}")
    out: dict[str, Any] = {}
    for key in FORM_VALUES:
        v = values.get(key)
        if v is None or v == "":
            continue
        if key in _ENUMS:
            if v not in _ENUMS[key]:
                return f"{key} : {v!r} n'est pas une valeur possible ({', '.join(_ENUMS[key])})"
            out[key] = v
        elif key == "furnished":
            if not isinstance(v, bool):
                return "furnished : true (meublé), false (non meublé) ou absent"
            out[key] = v
        elif key in _TEXTS:
            text = " ".join(str(v).split())[:_TEXTS[key]]
            if text:
                out[key] = text
        else:
            low, high, whole = _BOUNDS[key]
            n = _number(v)
            if n is None or not low <= n <= high or (whole and n != int(n)):
                kind = "un entier" if whole else "un nombre"
                return f"{key} : {kind} de {low:g} à {high:g} attendu"
            out[key] = int(n) if whole or n == int(n) else n
    if out.get("transaction") == "buy" or out.get("property_type") in _BARE:
        out.pop("furnished", None)
    return out


def criteria_note(form: dict[str, Any]) -> str:
    """The criteria a person sent from the search form, as the model reads them
    under their message (`service.to_message`): the words are for people."""
    return f"[Critères saisis dans la carte de recherche : {json.dumps(form, ensure_ascii=False)}]"  # equivalent mutant: ensure_ascii=None is as falsy as False


def _property_tax(r: dict[str, Any], home: Any) -> Optional[dict[str, Any]]:
    """The commune's estimate, when the model gave the commune and no tax."""
    insee = r.get("insee")
    if home.property_tax_annual is not None or not isinstance(insee, str) or not insee.strip():
        return None
    from .. import property_tax
    return property_tax.for_cashflow(insee.strip(), _number(r.get("surface")), home.units)


def _local_premium(r: dict[str, Any], home: Any) -> Optional[dict[str, Any]]:
    """What a furnished home asks more in the commune, when it is known and the
    calculation has a use for it."""
    insee = r.get("insee")
    if (home.furnished is None or home.furnished_premium_pct is not None
            or not isinstance(insee, str) or not insee.strip()):
        return None
    from .. import rents
    return rents.premium(insee.strip(), home.property_type)


def _changes(mine: dict[str, Any], mine_out: dict[str, Any], theirs: dict[str, Any],
             theirs_out: dict[str, Any]) -> list[str]:
    """What the person changed from the model's figures, in words: « loyer
    650 €/mois (au lieu de 700 €/mois) ». A figure left to its default on both
    sides is no change, even when the default moved with another figure."""
    mine_used, theirs_used = mine_out["figures"], theirs_out["figures"]
    lines = []
    for name, (label, _) in FIGURES.items():
        if name == "lots":
            now, was = _lots_text(mine_used["lots"]), _lots_text(theirs_used["lots"])
            if now != was:
                lines.append(f"{label} {now or 'aucun'} (au lieu de {was or 'aucun'})")
            continue
        given, before = mine.get(name), theirs.get(name)
        if given is None and before is None:
            continue
        if given is None:
            now = mine_used.get(name)
            # Taken from the person's lots (said on their line), or the same.
            if name in _FROM_LOTS and "lots" in mine or _same(now, before):
                continue
            lines.append(f"sans {label} (au lieu de {_figure(name, before)})" if now is None
                         else f"{label} {_origin(name, mine, mine_out)}, {_figure(name, now)} "
                              f"(au lieu de {_figure(name, before)})")
            continue
        was = theirs_used.get(name) if before is None else before
        if _same(given, was):
            continue
        origin = "" if before is not None else f" {_origin(name, theirs, theirs_out)}"
        lines.append(f"{label} {_figure(name, given)}"
                     + (f" (au lieu de {_figure(name, was)}{origin})" if was is not None else ""))
    return lines


def _origin(name: str, figures: dict[str, Any], out: dict[str, Any]) -> str:
    """Where a figure not given came from: the commune's taxe foncière, the
    lots, or the calculator's default."""
    if name == "property_tax_annual" and out.get("property_tax_estimate"):
        return "estimée"
    if name == "property_tax_annual" and out.get("property_tax_ad"):
        return "de l'annonce"
    return "des lots" if name in _FROM_LOTS and "lots" in figures else "par défaut"


def _lots_text(lots: Optional[list[dict[str, Any]]]) -> str:
    """« T2 300 €/mois, T3 410 €/mois + 30 €/mois de charges »."""
    return ", ".join(f"{lot['label']} {_figure('rent_monthly', lot['rent_monthly'])}"
                     + (f" + {_figure('rent_monthly', lot['charges_monthly'])} de charges"
                        if lot["charges_monthly"] else "")
                     for lot in lots or [])


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) \
            and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) < 0.005
    return bool(a == b)


def _figure(name: str, v: Any) -> str:
    """A figure as the recap writes it: « 1 200 € », « 3,5 % », « oui »."""
    from ..tools import cashflow
    if name == "tax_regime":
        return cashflow.REGIMES.get(str(v), str(v))
    if name == "property_type":
        return KINDS.get(str(v), str(v))
    if name == "furnished":
        return "meublé" if v else "non meublé"
    if isinstance(v, bool):
        return "oui" if v else "non"
    if isinstance(v, str):
        return v
    text = cashflow._eur(v).removesuffix(" €") if "€" in FIGURES[name][1] else cashflow._num(v)
    return FIGURES[name][1].format(text)


def readable(message: str) -> str:
    """A refusal of the calculator, with the figures' names in French."""
    for name, (label, _) in FIGURES.items():
        message = re.sub(rf"\b{name}\b", label, message)
    return message


def handle(name: str, args: dict[str, Any], exists: Exists,
           history: History = _price_history,
           texts: Texts = _cached_texts,
           cut: Exists = _cached_cut) -> tuple[str, Optional[dict[str, Any]]]:
    if name == "present_search_form":
        return present_search_form(args)
    if name == "present_listings":
        return present_listings(args, exists)
    if name == "present_price_chart":
        return present_price_chart(args, history)
    if name == "present_chart":
        return present_chart(args)
    if name == "present_cashflow":
        return present_cashflow(args, exists, texts, cut)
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
    if kind == "search_form":
        # Its answer, if any, is the next message: the criteria come with it.
        fields = ", ".join(str(f) for f in b.get("fields") or [])
        return f"- Formulaire de recherche « {title} » à remplir (critères : {fields})"
    if kind == "action":
        return actions.recap_line(b)
    if kind == "comparison":
        # Its figures came back in a result kept under `compact.STUB_OVER`: never masked.
        return f"- Tableau comparatif : {', '.join(str(i) for i in b.get('listing_ids') or [])}"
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
            f"{_lots_line(i.get('lots'))}{_checks_line(i.get('checks'))}" + _edited_line(i))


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


def _checks_line(checks: Any) -> str:
    """« ; à vérifier : Travaux annoncés, pas comptés ici : toiture… » — still
    open at the next turn."""
    return f" ; à vérifier : {' '.join(map(str, checks))}" if checks else ""


def _edited_line(i: dict[str, Any]) -> str:
    """The figures the person set on the card (`edit_cashflow`): the line above
    is computed from them, and they are theirs, not the model's."""
    changes = [str(c) for c in i.get("changes") or []]
    if not changes:
        return ""
    return ("\n    modifié par l'utilisateur sur la carte (ses chiffres font foi, ceux ci-dessus "
            "en sont recalculés) : " + " ; ".join(changes))


def _regimes_line(regimes: Any) -> str:
    """« ; après impôt selon le régime : nu micro −87 €, … » — a card stored
    before the comparison existed has none, and says nothing."""
    shown = [f"{r.get('short')} {r.get('cashflow_after_tax')} €"
             + (f" (loyer ajusté à {r.get('rent_monthly')} €)" if r.get("rent_adjusted") else "")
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
