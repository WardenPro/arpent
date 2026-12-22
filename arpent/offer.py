"""How much to offer for one ad: an opening offer, a target and a ceiling.

Pure functions, no I/O. `tools/listing_offer.py` feeds them, and the page, the
API and the assistant's `offer_advice` all read the same answer.

The reasoning, in the order it is applied:

1. **The anchor is what sold nearby**, never a percentage off the asking price.
   DVF records *signed* prices, so their median is already on the far side of
   the usual negotiation: no "customary discount" is taken off on top of it.
2. **The range is the precision of that median**, from the number of sales and
   their dispersion (`sale_margin`). It is measured on the sales. It says
   nothing about the state of this home, and the page says so. Whether the
   asking price is low or high is read on another scale, the middle half of
   the sales (p25 to p75).
3. **Works** are the reader's own figure, taken off the value of the nearby
   sales and *not* off the asking price: an ad already 30 000 € under its
   neighbours has priced 30 000 € of works in, and taking them off again would
   count them twice. Without a figure, the works are only said to be missing.
4. **The asking price caps everything**: no figure is ever above it.
5. **Time online** is worth something, but nothing here measures how much, so
   it is a small and bounded assumption (`TIME_*`). It says how far under the
   *asking* price a waiting seller may go, and the lower of the two references
   wins. They are never added: an ad that waits because it is 20 % too expensive
   is already brought down by the anchor, and the wait is the same fact again.

What is deliberately *not* taken off, because it would be counted twice:

* **A price already cut.** The cut is inside the asking price. It also restarts
  the count of days, since the seller has just moved.
* **The DPE.** The nearby sales hold old and energy-poor homes too, and
  `scoring.DPE_PENALTY` is a ranking factor, not a share of a price.
* The other text penalties (let, joint ownership…), for the same reason: they
  sort ads, nobody measured them in euros. They come out as things to check.

And when the sales cannot carry a figure, there is none: `advise` answers with
the reason instead.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Any, Optional

from . import market, scoring
from .detect.discount import IMPLAUSIBLE_DROP_PCT

# --------------------------------------------------------------- assumptions
#
# Not measurements. Each one is named on screen as an « hypothèse ».

# A seller whose price has not moved for this long gives up `TIME_STEP_PCT`
# more, up to `TIME_MAX_PCT` of the asking price.
TIME_STEP_DAYS = 60
TIME_STEP_PCT = 1.0
TIME_MAX_PCT = 3.0
# Works worth more than this share of the nearby sales' value: the home is a
# building site, and the price of homes in ordinary state no longer describes it.
WORKS_MAX_SHARE = 0.5

# ---------------------------------------------------------------- statistics

# Standard error of a median for normal data: 1.2533 · σ / √n. Two-sided 95 %.
_MEDIAN_SE = 1.2533
_Z95 = 1.96

# --------------------------------------------------------------- refusals

# What the ad's *title* says is being sold, when that is not a home: the €/m² of
# homes says nothing about it. The description is not enough to refuse on
# (« au-dessus d'un local commercial »), so there it is only something to check.
_OTHER_MARKET_TITLE = frozenset({
    "terrain_seul", "residence_loisirs", "local_commercial", "parking_cave"})
# Wherever it is written: a building sold whole has a bulk discount nobody has
# measured (TODO.md), and a plot one cannot build on is worth a tenth or less.
_OTHER_MARKET_ANYWHERE = frozenset({"immeuble_rapport", "non_constructible", "loisirs"})
_WORKS_FLAGS = ("travaux_lourds", "travaux")
_DPE_CHECKS = {
    "F": "DPE F : logement interdit à la location à partir de 2028. Rien n’est déduit pour "
         "autant : les ventes proches comptent aussi des logements énergivores.",
    "G": "DPE G : logement interdit à la location depuis 2025. Rien n’est déduit pour "
         "autant : les ventes proches comptent aussi des logements énergivores.",
}

_NBSP = "\u00a0"


def _eur(value: float) -> str:
    return f"{value:,.0f}".replace(",", "\u202f") + f"{_NBSP}€"


def _pct(value: float) -> str:
    return f"{abs(value):.1f}".removesuffix(".0").replace(".", ",") + f"{_NBSP}%"


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {many if n > 1 else one}"


def _distance(metres: float) -> str:
    if metres < 1000:
        return f"{metres:.0f}{_NBSP}m"
    return f"{metres / 1000:.1f}".replace(".", ",") + f"{_NBSP}km"


def _text(row: Mapping[str, Any]) -> str:
    return f"{row.get('title') or ''} {row.get('description') or ''}"


def _number(value: Any) -> Optional[float]:
    """A positive, finite figure, or None."""
    if isinstance(value, (int, float)) and math.isfinite(value) and value > 0:
        return float(value)
    return None


def unsupported(row: Mapping[str, Any]) -> Optional[str]:
    """Why this ad cannot have a suggested offer, whatever sold around it."""
    kind = row.get("kind")
    if kind == "for_rent":
        return "Location : il n’y a pas de prix d’achat à proposer."
    if kind != "for_sale":
        return "Le prix d’offre ne se calcule que pour un bien immobilier à vendre."
    if warning := scoring.sale_warning(dict(row)):
        return f"{warning} : le montant affiché n’est pas le prix d’une vente classique."
    if row.get("removed_at") is not None:
        return "Annonce retirée du site : le bien n’est plus proposé à ce prix."
    if _number(row.get("price")) is None:
        return "Annonce sans prix : rien à comparer aux ventes proches."
    ptype = row.get("property_type")
    if ptype == "immeuble":
        return ("Immeuble entier : il se vend moins cher au m² que ses logements un par un, "
                "et cette décote n’est pas mesurée ici.")
    if ptype not in ("apartment", "house", "land", "parking"):
        return "Type de bien non reconnu : on ne sait pas à quelles ventes le comparer."
    basis = market.basis_for(ptype)
    rules = scoring.RULES_BY_BASIS[basis]
    for penalty in scoring.text_penalties(_text(row), rules):
        if penalty.flag in _OTHER_MARKET_ANYWHERE:
            return _sentence(penalty.reason)
    for penalty in scoring.text_penalties(row.get("title"), rules):
        if penalty.flag in _OTHER_MARKET_TITLE:
            return _sentence(penalty.reason)
    if basis != market.UNIT and _number(row.get("surface")) is None:
        return "Surface absente de l’annonce : le prix au m² ne peut pas être comparé."
    if row.get("lat") is None or row.get("lng") is None:
        return "Annonce sans position : on ne sait pas quelles ventes sont proches."
    return None


def _sentence(reason: str) -> str:
    """A penalty's note (« bien occupé: pas de… (« loué ») ») as a line of the page."""
    text = reason.replace(": ", " : ", 1)
    return f"{text[:1].upper()}{text[1:]}."


# ------------------------------------------------------------- price history

def price_moves(levels: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The cuts among the asking prices seen, oldest first, and when the last
    change (cut or raise) happened. Seeing the same price twice is no change."""
    kept: list[Mapping[str, Any]] = []
    for level in levels:
        if not kept or level["price"] != kept[-1]["price"]:
            kept.append(level)
    # equivalent mutant: two prices in a row are never the same in `kept`
    cuts = sum(1 for a, b in pairwise(kept) if b["price"] < a["price"])
    first = kept[0]["price"] if kept else 0
    return {
        "cuts": cuts,
        "changed_at": kept[-1]["observed_at"] if len(kept) > 1 else None,
        "drop_pct": (first - kept[-1]["price"]) / first * 100 if first > 0 else 0.0,
    }


def time_allowance_pct(days: Optional[float]) -> float:
    """How far under the asking price a wait of `days` lets one go. Assumed."""
    if days is None:
        return 0.0
    return min(TIME_MAX_PCT, int(days / TIME_STEP_DAYS) * TIME_STEP_PCT)


# -------------------------------------------------------------------- range

def sale_margin(sample: Sequence[float], median: float) -> float:
    """How precisely the sales know their own median, as a share of it: the
    half-width of its 95 % interval. Sixty sales spread by ±20 % give ±6 %."""
    if len(sample) < 3 or median <= 0:
        return 0.0
    spread = scoring.MAD_SCALE * scoring.mad(sample, median) / median
    return _Z95 * _MEDIAN_SE * spread / math.sqrt(len(sample))


def rounding_step(price: float) -> int:
    """Offers are round figures, rounder on a dearer home."""
    for limit, step in ((20_000, 100), (100_000, 500), (500_000, 1_000)):
        if price < limit:
            return step
    return 5_000


def _offer(value: float, price: float) -> int:
    """`value` as an offer: down to a round figure, or the asking price itself
    when nothing says to go under it."""
    if value >= price:
        return round(price)
    step = rounding_step(price)
    return math.floor(value / step) * step


def _weakness(local: market.LocalMarket, grade: scoring.Grade) -> str:
    """What drags a low confidence down most, among the factors `scoring` multiplies."""
    size = min(1.0, local.n / scoring.FULL_COHORT)
    near = scoring.proximity_fit(local.radius_m)
    # Comparability is the geometric mean of the two fits, or the distance alone.
    distance = near if local.basis == market.UNIT else math.sqrt(near)
    factors = {
        "trop peu de ventes": size,
        "des prix trop dispersés": grade.confidence_raw / (size * grade.comparability),
        "des ventes trop éloignées": distance,
        "une surface trop différente de celle des ventes trouvées": grade.comparability / distance,
    }
    return min(factors, key=lambda k: factors[k])


# ------------------------------------------------------------------- advice

def _line(key: str, label: str, amount: Optional[float], detail: str, source: Optional[str],
          assumed: bool = False) -> dict[str, Any]:
    return {"key": key, "label": label, "amount": None if amount is None else round(amount),
            "detail": detail, "source": source, "assumed": assumed}


def refused(reason: str) -> dict[str, Any]:
    return {"status": "refused", "reason": reason, "advice": None}


def advise(
    row: Mapping[str, Any],
    local: Optional[market.LocalMarket],
    *,
    levels: Sequence[Mapping[str, Any]] = (),
    days_online: Optional[float] = None,
    works: Optional[float] = None,
    now: float,
) -> dict[str, Any]:
    """The offer for one ad, or why there is none.

    `row` is a cached listing, `local` the sales `market.local_markets_sync`
    found for it, `levels` the asking prices seen (oldest first), `works` the
    reader's own amount. `{status: "advice" | "refused", reason, advice}`.
    """
    if reason := unsupported(row):
        return refused(reason)
    basis = market.basis_for(row.get("property_type"))
    if local is None or not local.usable:
        return refused(
            f"Moins de {market.MIN_SALES_BY_BASIS[basis]} ventes comparables à moins de "
            f"{_distance(market.DEFAULT_MAX_RADIUS_M)} : pas de quoi fonder un prix.")
    if basis == market.LAND and local.scope != market.BUILDING_PLOTS:
        return refused("Trop peu de ventes de terrains à bâtir autour : celles trouvées mêlent "
                       "champs et parcelles constructibles, dont les prix n’ont rien à voir.")
    price = float(row["price"])
    surface = _number(row.get("surface")) if basis != market.UNIT else None
    grade = scoring.grade_property(
        price=price, surface=surface, basis=basis, cohort_values=local.sample,
        cohort_surfaces=local.surfaces, radius_m=local.radius_m,
        cohort_median=local.median_ppsqm, text=_text(row),
    )
    if grade.confidence == "low":
        return refused(f"Comparaison trop fragile, {_weakness(local, grade)} : "
                       f"{local.n} ventes jusqu’à "
                       f"{_distance(local.radius_m)}, confiance faible.")
    if grade.z is not None and grade.z <= -scoring.IMPLAUSIBLE_HARD_Z:
        return refused(f"Prix affiché {_pct(grade.decote_pct)} au-dessus des ventes proches : trop "
                       "loin d’elles pour qu’elles décrivent ce bien. Vérifiez la surface et le "
                       "type du bien.")

    sales_value = local.median_ppsqm * (surface or 1.0)
    works = works or 0.0
    if works >= WORKS_MAX_SHARE * sales_value:
        return refused(
            f"Travaux de {_eur(works)}, au moins la moitié de la valeur des ventes proches "
            f"({_eur(sales_value)}) : ces ventes, de logements en état courant, ne décrivent "
            "plus ce bien.")

    margin_pct = sale_margin(local.sample, local.median_ppsqm) * 100
    margin = sales_value * margin_pct / 100
    value = sales_value - works
    moves = price_moves(levels)
    days = days_online if moves["changed_at"] is None else (now - moves["changed_at"]) / 86400
    time_pct = time_allowance_pct(days)
    waiting = price * (1 - time_pct / 100)

    opening, target, ceiling = (
        _offer(v, price) for v in (min(value - margin, waiting), min(value, waiting),
                                   min(value + margin, price)))
    # The whole cost against the sales: works included, on the asking price's side.
    # « Low » and « high » are read on the middle half of the sales, the band the
    # page draws beside the price. The margin is no yardstick for one home: it
    # shrinks with the number of sales, the difference between two homes does not.
    gap_pct = (price - value) / sales_value * 100
    all_in = (price + works) / (surface or 1.0)
    position = ("below" if all_in < local.p25_ppsqm else
                "above" if all_in > local.p75_ppsqm else "at")

    return {"status": "advice", "reason": None, "advice": {
        "opening": opening,
        "target": target,
        "ceiling": ceiling,
        "price": round(price),
        "position": position,
        "gap_pct": round(gap_pct, 1),
        "verdict": _verdict(position, gap_pct, works, firm=opening >= price),
        "confidence": grade.confidence,
        "n_sales": local.n,
        "radius_m": round(local.radius_m),
        "margin_pct": round(margin_pct, 1),
        "works": round(works),
        "lines": _lines(row, local, price=price, surface=surface, sales_value=sales_value,
                        works=works, waiting=waiting, time_pct=time_pct, days=days,
                        moves=moves, target=target, penalties=grade.penalties),
        "checks": _checks(row, local, grade, position=position, moves=moves, works=works),
        "assumptions": _assumptions(local, margin_pct, works),
    }}


def _verdict(position: str, gap_pct: float, works: float, *, firm: bool) -> str:
    """`firm`: nothing here says to go under the asking price."""
    all_in = ", travaux compris" if works else ""
    if position == "below":
        return (f"Prix affiché déjà bas : {_pct(gap_pct)} sous les ventes proches{all_in}. "
                "Vérifiez pourquoi avant d’offrir ; rien ne justifie de proposer beaucoup moins.")
    if position == "above":
        return f"Prix affiché {_pct(gap_pct)} au-dessus des ventes proches{all_in}."
    # Under a tenth of a percent, the figure would read « 0 % au-dessus ».
    level = ("au niveau" if abs(gap_pct) < 0.05 else
             # equivalent mutant: a gap of 0 is « au niveau », above
             f"{_pct(gap_pct)} {'au-dessus' if gap_pct > 0 else 'en dessous'}")
    return (f"Prix affiché courant : {level} de la médiane des ventes proches{all_in}."
            + (" Elles ne donnent pas d’argument pour proposer moins." if firm else ""))


def _lines(
    row: Mapping[str, Any], local: market.LocalMarket, *, price: float,
    surface: Optional[float], sales_value: float, works: float, waiting: float,
    time_pct: float, days: Optional[float], moves: Mapping[str, Any], target: int,
    penalties: Sequence[scoring.Penalty],
) -> list[dict[str, Any]]:
    """From the nearby sales to the target. The amounts add up to it."""
    median = local.median_ppsqm
    rate = (f"{_eur(median)}/m² × {surface:g}{_NBSP}m²".replace(".", ",") if surface
            else "prix entier")
    lines = [_line(
        "sales", "Ventes proches", sales_value,
        f"Médiane de {local.n} ventes comparables jusqu’à "
        f"{_distance(local.radius_m)} : {rate}.", "Ventes DVF")]

    if works:
        lines.append(_line(
            "works", "Travaux", -works,
            "Déduits du prix des ventes proches, supposées en état courant, et non du prix "
            "affiché.", "Votre montant", assumed=True))
    else:
        said = next((p for f in _WORKS_FLAGS for p in penalties if p.flag == f), None)
        lines.append(_line(
            "works", "Travaux", None,
            "L’annonce en parle, mais leur montant n’est pas compté : saisissez un devis."
            if said else "Saisissez un montant s’il y en a à prévoir.",
            "Annonce" if said else None))

    base = sales_value - works
    if base > price:
        lines.append(_line("asking", "Ramené au prix affiché", price - base,
                           "Une offre ne dépasse jamais le prix demandé.", "Annonce"))
        base = price

    lines.append(_time_line(row, price=price, base=base, waiting=waiting, time_pct=time_pct,
                            days=days, moves=moves))
    if moves["cuts"]:
        net = (f" ({_pct(moves['drop_pct'])} de moins depuis la première observation)"
               if moves["drop_pct"] > 0 else "")
        lines.append(_line(
            "cuts", _count(moves["cuts"], "baisse déjà faite", "baisses déjà faites"), None,
            f"Déjà dans le prix affiché{net} : rien de plus à déduire.", "Historique du prix"))

    rounding = target - sum(line["amount"] or 0 for line in lines)
    if rounding:
        lines.append(_line("rounding", "Arrondi", rounding, "À un montant rond.", None))
    return lines


def _time_line(row: Mapping[str, Any], *, price: float, base: float, waiting: float,
               time_pct: float, days: Optional[float], moves: Mapping[str, Any]) -> dict[str, Any]:
    label, source = "Durée en ligne", "Dates de l’annonce"
    if days is None:
        return _line("time", label, None, "Date de mise en ligne inconnue : rien de déduit.", source)
    # Our first sighting is later than the real start: a floor, said as one.
    least = "au moins " if moves["changed_at"] is None and row.get("posted_at") is None else ""
    since = f"{least}{_count(max(0, int(days)), 'jour', 'jours')} au prix actuel"
    if not time_pct:
        return _line("time", label, None,
                     f"{since[:1].upper()}{since[1:]} : trop peu pour en tenir compte.", source)
    allowed = f"{since[:1].upper()}{since[1:]} : jusqu’à {_pct(time_pct)} sous le prix affiché"
    if waiting >= base:
        return _line(
            "time", label, None,
            f"{allowed}. L’offre visée est déjà {_pct((price - base) / price * 100)} en dessous : "
            "rien de plus à déduire.", source, assumed=True)
    return _line("time", label, waiting - base, f"{allowed}.", source, assumed=True)


def _checks(row: Mapping[str, Any], local: market.LocalMarket, grade: scoring.Grade, *,
            position: str, moves: Mapping[str, Any], works: float) -> list[str]:
    """What to ask before offering: each one could change the price, none is counted."""
    out = []
    if position == "below":
        out.append(
            "Un prix si bas a d’ordinaire une raison : état réel, surface, occupation, charges, "
            "servitudes."
            if grade.z is None or grade.z < scoring.IMPLAUSIBLE_KNEE_Z else
            "Écart inhabituel avec les ventes proches : une erreur de surface, un bien occupé ou "
            "une vente particulière l’expliquent plus souvent qu’une bonne affaire.")
    if position == "above":
        # `value` and the sample share one unit: a €/m², or a whole price.
        beaten = grade.value > max(local.sample)
        per = "" if local.basis == market.UNIT else " au m²"
        out.append(
            (f"Aucune des {local.n} ventes proches n’a atteint ce prix{per}. " if beaten else "")
            + "Demandez ce qui justifie ce prix : état, étage, vue, extérieur, prestations. Sans "
              "raison solide, le vendeur peut refuser une offre au prix des ventes.")
    if moves["drop_pct"] >= IMPLAUSIBLE_DROP_PCT:
        out.append(f"Prix baissé de {_pct(moves['drop_pct'])} : vérifiez que c’est bien le prix "
                   "du bien entier (vente à terme, erreur de saisie).")
    # Works have their own line; the heavy ones are a warning until an amount is typed.
    told = _WORKS_FLAGS if works else ("travaux",)
    out += [f"{_sentence(p.reason)[:-1]}, non compté ici."
            for p in grade.penalties if p.flag not in told]
    if local.basis == market.BUILT:
        # equivalent mutant: whatever stands for an unknown letter has no check
        if check := _DPE_CHECKS.get((row.get("dpe") or "").strip().upper()):
            out.append(check)
    if row.get("property_type") == "house":
        out.append("Le terrain n’entre pas dans le calcul : les maisons sont comparées au m² "
                   "habitable.")
    if row.get("seller_kind") == "pro":
        out.append("Vendeur professionnel : demandez si ses honoraires sont dans le prix affiché, "
                   "les ventes DVF ne les comprennent pas toujours.")
    return out


def _assumptions(local: market.LocalMarket, margin_pct: float, works: float) -> list[str]:
    out = [
        "Estimation, pas une expertise : elle ne remplace ni une visite, ni l’avis d’un professionnel.",
        f"Fourchette de ± {_pct(margin_pct)} autour des ventes proches : la précision de leur "
        f"médiane sur {local.n} ventes, pas l’état de ce bien.",
        f"Hypothèse, non mesurée : un vendeur accepte {_pct(TIME_STEP_PCT)} de moins par tranche de "
        f"{TIME_STEP_DAYS} jours au même prix, {_pct(TIME_MAX_PCT)} au plus.",
    ]
    if works:
        out.append("Hypothèse, non mesurée : les ventes proches sont en état courant, et les "
                   "travaux saisis y ramènent ce bien.")
    out.append("Les ventes ne sont pas corrigées de l’évolution des prix depuis leur date.")
    out.append("Hors frais de notaire.")
    return out
