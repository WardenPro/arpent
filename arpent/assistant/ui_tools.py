"""Tools the model calls to *show* something, answered by the site itself.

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
