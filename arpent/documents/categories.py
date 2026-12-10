"""What a document is about, for the knowledge base (lot 16).

The category only sorts the page and tells the assistant where to look: a
wrong guess costs a click, never a refusal. So the guess is a plain count of
telling words in the name and the first pages, accents and case ignored.
"""
from __future__ import annotations

import re
import unicodedata

# key → label shown on the page; the order is the page's order.
CATEGORIES: dict[str, str] = {
    "revenus": "Revenus",
    "financement": "Financement",
    "epargne": "Épargne et banque",
    "bien": "Bien immobilier",
    "autre": "Autres",
}

_WORDS: dict[str, tuple[str, ...]] = {
    "revenus": ("bulletin de paie", "bulletin de salaire", "fiche de paie", "salaire",
                "net a payer", "net imposable", "avis d'impot", "avis d'imposition",
                "revenu fiscal", "employeur", "conges payes", "pension", "retraite"),
    "financement": ("offre de pret", "pret immobilier", "taux nominal", "taeg", "mensualite",
                    "tableau d'amortissement", "capacite d'emprunt", "simulation", "emprunt",
                    "courtier", "assurance emprunteur", "duree du pret", "accord de principe"),
    "epargne": ("releve de compte", "releve bancaire", "solde", "livret", "epargne",
                "assurance vie", "apport", "virement", "iban", "pel"),
    "bien": ("compromis", "promesse de vente", "diagnostic", "dpe", "acte de vente",
             "copropriete", "proces-verbal", "assemblee generale", "cadastre", "notaire",
             "surface habitable", "loi carrez", "amiante", "taxe fonciere"),
}
_GUESS_CHARS = 6000


def fold(text: str) -> str:
    """Lower case, no accents, one kind of apostrophe: what the matching compares."""
    text = unicodedata.normalize("NFKD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def guess(name: str, text: str) -> str:
    sample = fold(f"{name}\n{text[:_GUESS_CHARS]}")
    scores = {key: sum(len(re.findall(r"\b" + re.escape(w) + r"\b", sample)) for w in words)
              for key, words in _WORDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] else "autre"
