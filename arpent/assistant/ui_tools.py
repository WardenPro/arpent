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

from .providers.base import ToolSpec

MAX_IDS = 20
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
    "Affiche dans la conversation le graphique de l'évolution du prix médian au m² "
    "d'une ville, trimestre par trimestre, mesuré par le site sur les ventes "
    "notariées DVF : la ville face à son département, et ses secteurs "
    "(arrondissements, ou communes voisines). Appelle-le dès que tu parles du "
    "niveau ou de l'évolution des prix d'une ville. Renvoie les derniers chiffres : "
    "cite-les tels quels.",
    {
        "type": "object",
        "properties": {
            "commune": {"type": "string", "maxLength": 80,
                        "description": "nom de la commune (« Bordeaux », « Paris ») ou code INSEE"},
            "property_type": {"type": "string", "enum": ["apartment", "house", "all"]},
            "since_year": {"type": "integer", "minimum": 2014},
        },
        "required": ["commune"],
    },
)

PRESENT_CHART = ToolSpec(
    "present_chart",
    "Affiche un graphique simple (barres ou courbe) de chiffres DÉJÀ obtenus par tes "
    "outils : comparer des annonces (prix au m², décote), des scénarios de "
    "financement, des loyers… Jamais de chiffre inventé ou estimé de tête ; cite la "
    "source. Pour les prix d'une ville, préfère present_price_chart.",
    {
        "type": "object",
        "properties": {
            "title": {"type": "string", "maxLength": 80},
            "subtitle": {"type": "string", "maxLength": 120},
            "kind": {"type": "string", "enum": ["bar", "line"]},
            "unit": {"type": "string", "maxLength": 12, "description": "ex. « €/m² », « € », « % »"},
            "labels": {"type": "array", "items": {"type": "string", "maxLength": 40},
                       "minItems": 1, "maxItems": MAX_POINTS},
            "series": {
                "type": "array", "minItems": 1, "maxItems": MAX_SERIES,
                "items": {"type": "object", "properties": {
                    "name": {"type": "string", "maxLength": 40},
                    "values": {"type": "array", "items": {"type": ["number", "null"]}},
                }, "required": ["name", "values"]},
            },
            "source": {"type": "string", "maxLength": 80,
                       "description": "l'outil ou la donnée d'où viennent les chiffres"},
        },
        "required": ["title", "kind", "labels", "series", "source"],
    },
)

UI_TOOLS = [PRESENT_LISTINGS, PRESENT_PRICE_CHART, PRESENT_CHART]
UI_NAMES = frozenset(t.name for t in UI_TOOLS)

# ids → those that exist in the cache (the API passes a real lookup).
Exists = Callable[[list[str]], set[str]]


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


def handle(name: str, args: dict[str, Any], exists: Exists,
           history: History = _price_history) -> tuple[str, Optional[dict[str, Any]]]:
    if name == "present_listings":
        return present_listings(args, exists)
    if name == "present_price_chart":
        return present_price_chart(args, history)
    if name == "present_chart":
        return present_chart(args)
    return _error(f"outil d'interface inconnu : {name}"), None


def _error(msg: str) -> str:
    return json.dumps({"error": msg}, ensure_ascii=False)


# Where a model that forgot present_listings still names an ad: a link to it.
# Leboncoin ends its URLs with the ad's number, the site with /annonces/<id>.
_URL = re.compile(r"https?://[^\s)\]>\"'<]+")
_SITE_LINK = re.compile(r"(?<![\w.])/annonces/([A-Za-z0-9_-]+)")
_TAIL = re.compile(r"/([A-Za-z0-9_-]+?)(?:\.html?)?/?(?:[?#].*)?$")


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
