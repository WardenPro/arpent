"""Tools the model calls to *show* something, answered by the site itself.

`present_listings` is how the assistant produces the reference capture's card
(« Annonces à Paris — La plus proche de votre demande », « Ouvrir à droite »):
the model picks ids and filters, the front renders them. The ids are checked
against the cache first — a model that invents an id gets told so, and the
card never shows an ad that does not exist.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Optional

from .providers.base import ToolSpec

MAX_IDS = 20

PRESENT_LISTINGS = ToolSpec(
    "present_listings",
    "Affiche à l'utilisateur une sélection d'annonces trouvées avec search_cache, "
    "la meilleure en premier, sous forme de carte cliquable avec « Ouvrir à droite ». "
    "Passe les mêmes filtres que la recherche, pour « Voir les N annonces ».",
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

UI_TOOLS = [PRESENT_LISTINGS]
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


def handle(name: str, args: dict[str, Any], exists: Exists) -> tuple[str, Optional[dict[str, Any]]]:
    if name == "present_listings":
        return present_listings(args, exists)
    return _error(f"outil d'interface inconnu : {name}"), None


def _error(msg: str) -> str:
    return json.dumps({"error": msg}, ensure_ascii=False)
