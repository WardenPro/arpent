"""Hand-crafted SeLoger pages and payloads for the offline parser tests.

Built from what `arpent/adapters/seloger.py` reads, field by field:
- the SSR search page (`/classified-search?`): `h1` with the total, one
  `div#classified-card-<id>` per ad holding the covering link
  (`data-testid="card-mfe-covering-link-testid"`, `href`, `title`) and the
  visible fields one per text node;
- the legacy BFF cards (`pricing`, `localisation`, `photos`, `contact`,
  `tags`, `nature`, `classifiedURL`) and the `__NEXT_DATA__` paths that hold them;
- the detail page blob `window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse("…")`,
  a JSON document encoded a second time as a JavaScript string.

Values are synthetic (no real ad, agency or person); the structure is the one
the parser walks. French typography is kept on purpose: narrow no-break spaces
(U+202F) between thousands and a no-break space (U+00A0) before the euro sign.
"""
from __future__ import annotations

import json
from html import escape

NNBSP = " "  # narrow no-break space, SeLoger's thousands separator
NBSP = " "

# ---------------------------------------------------------------- search page

SERP_TOTAL_H1 = f"2{NNBSP}148 maisons et appartements à vendre – Annecy"

SERP_CARD_FULL = {
    "id": "201234567",
    "href": "https://www.seloger.com/annonces/achat/appartement/annecy-74/201234567.htm",
    "title": (f"Appartement à vendre - Annecy - 1{NNBSP}130{NNBSP}000 € - "
              "3 pièces, 2 chambres, 103,8 m²"),
    "lines": [
        "Appartement",
        f"1{NNBSP}130{NNBSP}000{NBSP}€",
        f"10{NNBSP}886{NBSP}€/m²",
        "3 pièces",
        "2 chambres",
        "103,8 m²",
        "C",
        "Vieille Ville, Annecy (74000)",
    ],
}

# Nothing visible but the link: price, rooms, surface and city come from the title.
SERP_CARD_TITLE_ONLY = {
    "id": "201234568",
    "href": "/annonces/achat/maison/sevrier-74/201234568.htm",
    "title": f"Maison à vendre - Sévrier - 895{NNBSP}000 € - 5 pièces, 4 chambres, 160 m²",
    "lines": ["Nouveauté"],
}

# No covering link at all: the URL is rebuilt from the card id.
SERP_CARD_NO_LINK = {
    "id": "201234569",
    "href": None,
    "title": None,
    "lines": [f"249{NNBSP}000{NBSP}€", "2 pièces", "Annecy (74000)"],
}

# `classified-card-` with nothing after it: no id, no listing.
SERP_CARD_NO_ID = {"id": "", "href": "/annonces/x.htm", "title": "x - y", "lines": ["1 €"]}


def serp_card_html(card: dict) -> str:
    link = ""
    if card["href"] is not None:
        link = (f'<a data-testid="card-mfe-covering-link-testid" '
                f'href="{escape(card["href"])}" title="{escape(card["title"] or "")}"></a>')
    spans = "".join(f"<span>{escape(line)}</span>" for line in card["lines"])
    return f'<div id="classified-card-{escape(card["id"])}">{link}<div>{spans}</div></div>'


def serp_html(cards: list[dict], h1: str | None = SERP_TOTAL_H1) -> str:
    head = f"<h1>{escape(h1)}</h1>" if h1 is not None else ""
    body = "".join(serp_card_html(c) for c in cards)
    return f"<!doctype html><html><body><main>{head}<section>{body}</section></main></body></html>"


SERP_HTML = serp_html([SERP_CARD_FULL, SERP_CARD_TITLE_ONLY, SERP_CARD_NO_LINK, SERP_CARD_NO_ID])

# ------------------------------------------------------------ legacy BFF cards

CARD_FULL = {
    "id": 301234567,
    "classifiedURL": "https://www.seloger.com/annonces/achat/appartement/annecy-74/301234567.htm",
    "title": "Appartement 3 pièces 68 m²",
    "description": "Appartement traversant, proche du lac.",
    "pricing": {"price": 425000, "pricePerMeter": 6250},
    "localisation": {
        "city": "Annecy",
        "postalCode": "74000",
        "departmentLabel": "Haute-Savoie",
        "latitude": 45.9,
        "longitude": 6.12,
    },
    "photos": [
        "https://v.seloger.com/s/width/800/visuels/0/a/1.jpg",
        {"url": "https://v.seloger.com/s/width/800/visuels/0/a/2.jpg"},
        {"src": "https://v.seloger.com/s/width/800/visuels/0/a/3.jpg"},
        {"href": "https://v.seloger.com/s/width/800/visuels/0/a/4.jpg"},
        {"url": None},
        42,
    ],
    "contact": {"agencyName": "Agence Exemple Immobilier", "profileType": "AGENCY"},
    "rooms": 3,
    "bedrooms": 2,
    "surface": 68,
    "energy": "c",
    "ges": "B",
    "tags": ["Terrasse", "Ascenseur", "Cave", "Garage", "3 pièces", "2 chambres", 7],
    "nature": 1,
    "publicationDate": "2026-05-28T10:00:00Z",
}

# Second naming scheme seen on other BFF payloads.
CARD_ALT_NAMES = {
    "hashID": "h-9f8e7d",
    "url": "https://www.seloger.com/annonces/location/maison/sevrier-74/h-9f8e7d.htm",
    "price": "1450",
    "location": {
        "cityLabel": "Sévrier",
        "zipCode": "74320",
        "regionLabel": "Auvergne-Rhône-Alpes",
        "lat": 45.86,
        "lng": 6.14,
    },
    "seller": {"name": "Particulier Exemple", "type": "particulier"},
    "energyRate": "Non communiqué",
    "gesRate": "e",
    "tags": ["Jardin", "Piscine", "Balcon", "Parking privé", "4 pièces", "3 chambres", "92,5 m²"],
    "nature": "Maison de ville",
    "creationDate": "2026-06-02T08:30:00Z",
}

CARD_MINIMAL = {"estateId": 401234567}

NEXT_DATA_SEARCH = {
    "props": {
        "pageProps": {
            "cards": {"list": [CARD_FULL, CARD_ALT_NAMES], "pagination": {"total": 1234}},
        },
    },
}

NEXT_DATA_DETAIL = {"props": {"pageProps": {"classified": CARD_FULL}}}


def next_data_html(data: dict) -> str:
    return (
        '<html><head><script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(data)}</script></head><body></body></html>"
    )


# --------------------------------------------------------------- detail page

UFRN_BLOB = {
    "app_cldp": {
        "data": {
            "classified": {
                "id": "cldp-7a6b5c",
                "metadata": {"legacyId": 501234567},
                "rawData": {"propertyTypeLabel": "Appartement"},
                "sections": {
                    "price": {"base": {"main": {"value": {"main": {
                        "ariaLabel": f"Prix : 425{NNBSP}000{NBSP}€",
                    }}}}},
                    "description": {
                        "headline": "Appartement 3 pièces avec vue",
                        "description": "Séjour lumineux, balcon filant et piscine dans la résidence.",
                    },
                    "location": {"address": {"city": "Annecy", "zipCode": "74000"}},
                    "hardFacts": {"facts": [
                        {"type": "numberOfRooms", "value": "3"},
                        {"type": "numberOfBedrooms", "splitValue": "2", "value": "2 chambres"},
                        {"type": "livingSpace", "value": "68"},
                        {"type": "plotSpace", "splitValue": "120", "value": "120 m²"},
                        {"type": "floor", "value": "2e étage"},
                    ]},
                    "features": {
                        "preview": [{"value": "Terrasse"}, {"icon": "ascenseur-icon"}],
                        "details": {"categories": [
                            {"title": "Extérieur", "elements": [{"value": "Jardin"}, "bruit"]},
                            {"title": "Annexes", "elements": [{"value": "Box de stationnement"}]},
                        ]},
                    },
                    "energy": {"certificates": [{"features": [
                        {"type": "energyClassification", "value": "C"},
                        {"type": "greenhouseGasClassification", "value": "B"},
                        {"type": "energyClassification", "value": "A"},
                    ]}]},
                    "gallery": {"images": [
                        {"url": "https://v.seloger.com/s/width/1200/visuels/1.jpg"},
                        {"src": "https://v.seloger.com/s/width/1200/visuels/2.jpg"},
                        {"alt": "sans adresse"},
                    ]},
                },
            },
        },
    },
}

# Older detail layout: `details` is a list of groups (`items`) or bare features.
UFRN_DETAILS_AS_LIST = [
    {"title": "Intérieur", "items": [{"value": "Cave"}]},
    {"title": "Sécurité", "items": "pas une liste"},
    {"value": "Digicode"},
    "bruit",
]

# A real page is ~1 MB; the parser treats anything under 5 000 characters as a block page.
PAGE_PADDING = "<!-- " + "seloger " * 700 + "-->"


def ufrn_detail_html(blob: object) -> str:
    """The blob as SeLoger embeds it: JSON, encoded again as a JS string literal."""
    literal = json.dumps(json.dumps(blob))[1:-1]
    return (
        f"<!doctype html><html><head>{PAGE_PADDING}</head><body>"
        f'<script>window["__UFRN_LIFECYCLE_SERVERREQUEST__"]=JSON.parse("{literal}");</script>'
        "</body></html>"
    )


def padded(html_body: str) -> str:
    return f"<!doctype html><html><head>{PAGE_PADDING}</head><body>{html_body}</body></html>"
