"""Offline tests for aggregate stats helpers."""
from __future__ import annotations

import pytest

from arpent import search_index, server
from arpent.aggregate import _quantile, stats, with_gap_from_median
from arpent.assistant import mcp_bridge
from arpent.schemas import Listing, Money
from arpent.tools import cache_search


def make(price: float, surface: float | None = None) -> Listing:
    attrs = {"Surface habitable": f"{surface} m²"} if surface else {}
    return Listing(
        site="test",
        id=str(id(price)),
        url=f"https://x/{price}",
        title="t",
        price=Money(amount=price),
        attributes=attrs,
    )


def test_stats_price():
    ls = [make(100), make(200), make(300), make(400), make(500)]
    s = stats(ls, metric="price")
    assert s["count"] == 5
    assert s["min"] == 100
    assert s["max"] == 500
    assert s["median"] == 300
    assert s["mean"] == 300
    assert s["p25"] == 200
    assert s["p75"] == 400


def test_stats_price_per_sqm():
    ls = [make(100000, 50), make(200000, 50), make(300000, 50)]
    s = stats(ls, metric="price_per_sqm")
    assert s["count"] == 3
    assert s["median"] == 4000  # 200000/50


def test_stats_interpolates_quartiles_on_unsorted_even_sample():
    s = stats([make(500), make(200), make(100), make(300), make(0)])
    assert (s["min"], s["p25"], s["median"], s["p75"], s["max"]) == (100, 175, 250, 350, 500)


def test_two_prices_interpolate_between_the_endpoints():
    s = stats([make(30), make(10)])
    assert (s["p25"], s["median"], s["p75"]) == (15, 20, 25)
    assert _quantile([10, 30], 1) == 30


def test_stats_skips_missing_metric():
    ls = [make(100), make(200, 50)]  # only second has surface
    s = stats(ls, metric="price_per_sqm")
    assert s["count"] == 1
    assert s["median"] == 200 / 50


def test_stats_empty():
    assert stats([], metric="price") == {"metric": "price", "count": 0}


def test_stats_unknown_metric_raises():
    with pytest.raises(ValueError):
        stats([], metric="foo")


def test_gap_pct_below_median():
    ls = [make(100000, 50), make(200000, 50), make(400000, 50)]
    # median price/m² = 4000 ; the first is 2000/m² → -50% gap
    out = with_gap_from_median(ls, metric="price_per_sqm")
    gaps = [d["_gap_pct"] for d in out]
    assert gaps[0] == pytest.approx(-50.0)
    assert gaps[1] == pytest.approx(0.0)
    assert gaps[2] == pytest.approx(100.0)


def test_gap_pct_handles_missing_metric():
    ls = [make(100)]  # no surface
    out = with_gap_from_median(ls, metric="price_per_sqm")
    assert out[0]["_gap_pct"] is None


def test_a_one_euro_price_counts_towards_the_median():
    rows = with_gap_from_median([make(1), make(3)], metric="price")
    assert [row["_gap_pct"] for row in rows] == [-50, 50]


def test_gap_preserves_order_and_uses_only_positive_values_for_the_median():
    out = with_gap_from_median([make(0, 50), make(100), make(200, 50), make(600, 50)])
    assert [row["_value"] for row in out] == [0, None, 4, 12]
    assert [row["_gap_pct"] for row in out] == [-100, None, -50, 50]


def ad(ident: str, price: float, title: str = "Appartement", **extra) -> dict:
    """An ad as `search` returns it: no `kind`, only the URL says it is a sale."""
    return {"site": "leboncoin", "id": ident, "title": title,
            "url": f"https://www.leboncoin.fr/ad/ventes_immobilieres/{ident}",
            "price": {"amount": price, "currency": "EUR"},
            "attributes": {"Surface habitable": "50 m²"}, **extra}


ORDINARY = [ad("a", 290_000), ad("b", 300_000), ad("c", 310_000)]
SPECIAL = [ad("viager", 60_000, "Appartement en viager occupé"), ad("euro", 1)]


@pytest.mark.parametrize("metric, median", [("price", 300_000), ("price_per_sqm", 6000)])
async def test_stats_tool_leaves_special_sales_out_and_says_so(metric, median):
    out = await server.listings_stats(ORDINARY + SPECIAL, metric=metric)
    assert (out["count"], out["median"], out["min"]) == (3, median, 290_000 * median / 300_000)
    assert out["caveats"] == [
        "2 vente(s) hors calcul, prix non comparable : Prix symbolique, Viager."]


async def test_stats_tool_says_nothing_when_nothing_is_left_out():
    assert "caveats" not in await server.listings_stats(ORDINARY)


async def test_stats_tool_keeps_every_ad_for_the_surface():
    out = await server.listings_stats(ORDINARY + SPECIAL, metric="surface")
    assert out["count"] == 5
    assert "caveats" not in out


@pytest.mark.parametrize("metric", ["price", "price_per_sqm"])
async def test_gap_tool_lists_special_sales_with_their_warning_and_no_gap(metric):
    out = await server.listings_gap(ORDINARY + SPECIAL, metric=metric)
    by_id = {d["id"]: d for d in out}
    assert [d["id"] for d in out] == ["a", "b", "c", "viager", "euro"]
    assert by_id["b"]["_gap_pct"] == 0
    assert "price_warning" not in by_id["b"]
    for ident, warning in (("viager", "Viager"), ("euro", "Prix symbolique")):
        d = by_id[ident]
        assert (d["price_warning"], d["_value"], d["_gap_pct"]) == (warning, None, None)


async def test_gap_tool_never_ranks_a_special_sale_as_a_deal():
    cheap = ad("deal", 200_000)
    out = await server.listings_gap(ORDINARY + SPECIAL + [cheap], max_gap_pct=-20.0)
    assert [d["id"] for d in out] == ["deal"]


async def test_gap_tool_still_compares_the_surface_of_a_special_sale():
    viager = (await server.listings_gap(ORDINARY + SPECIAL, metric="surface"))[3]
    assert (viager["price_warning"], viager["_value"], viager["_gap_pct"]) == ("Viager", 50, 0)


async def test_the_description_and_the_kind_of_an_ad_are_read():
    told = ad("told", 60_000, description="Vente en nue-propriété.")
    typed = ad("typed", 1, url="https://x/typed", kind="for_sale")
    out = await server.listings_gap([told, typed])
    assert [d["price_warning"] for d in out] == ["Nue-propriété", "Prix symbolique"]


async def test_a_warning_already_on_the_ad_is_kept():
    # What the assistant copies from a `search_cache` card, without the text it was read in.
    out = await server.listings_stats(ORDINARY + [ad("v", 60_000, price_warning="Viager")])
    assert (out["count"], out["median"]) == (3, 300_000)


@pytest.mark.parametrize("extra", [
    {"url": "https://www.leboncoin.fr/ad/locations/1"},
    {"url": "https://x/unknown"},
    {"kind": "for_rent"},
])
async def test_nothing_is_left_out_of_an_ad_not_known_to_be_a_sale(extra):
    out = await server.listings_stats([ad("r", 1, "Studio en viager", **extra)])
    assert out["count"] == 1
    assert "caveats" not in out


async def test_stats_tool_with_special_sales_only_counts_none_and_says_why():
    out = await server.listings_stats([ad("euro", 1)])
    assert out == {"metric": "price", "count": 0, "caveats": [
        "1 vente(s) hors calcul, prix non comparable : Prix symbolique."]}


@pytest.mark.parametrize("path, warned", [("achat", True), ("location", False)])
async def test_a_seloger_url_says_whether_the_ad_is_a_sale(path, warned):
    url = f"https://www.seloger.com/annonces/{path}/appartement/annecy-74/1.htm"
    out = await server.listings_gap([ad("s", 1, url=url, site="seloger")])
    assert ("price_warning" in out[0]) is warned
    assert search_index.typed_fields(Listing.model_validate(ad("s", 1, url=url)), {})[
        "kind"] == ("for_sale" if warned else "for_rent")


def card(ident: str, price: float | None, surface: float | None = 50, **stored) -> dict:
    """An ad as `search_cache` answers it: a flat price and surface, no attributes."""
    row = {"id": ident, "site": "leboncoin", "kind": "for_sale", "title": "Appartement",
           "url": f"https://x/{ident}", "price": price, "surface": surface, **stored}
    return cache_search.card(row, None)


CARDS = [card("a", 290_000.0), card("b", 300_000.0), card("c", 310_000.0)]


@pytest.mark.parametrize("metric, median", [
    ("price", 300_000), ("price_per_sqm", 6000), ("surface", 50)])
async def test_the_tools_read_the_cards_of_search_cache(metric, median):
    special = [card("v", 60_000, description="Vente en viager occupé."), card("e", 1)]
    out = await server.listings_stats(CARDS + special, metric=metric)
    assert (out["count"], out["median"]) == (5 if metric == "surface" else 3, median)
    gaps = await server.listings_gap(CARDS, metric=metric)
    assert [d["_gap_pct"] for d in gaps][1] == 0


async def test_a_card_keeps_its_own_kind_and_surface():
    # Neither its URL nor attributes say anything: only the card's own fields do.
    rent = card("r", 1, kind="for_rent")
    out = await server.listings_gap([rent], metric="surface")
    assert (out[0]["_value"], out[0]["price"]["amount"]) == (50, 1)
    assert "price_warning" not in out[0]


async def test_a_card_without_price_or_surface_still_reads():
    bare = card("n", None, surface=None)
    out = await server.listings_gap([bare, card("p", None)], metric="surface")
    assert [d["_value"] for d in out] == [None, 50]


async def test_an_abridged_card_of_the_assistant_still_reads():
    # A crowded page is cut down to these keys before the model sees it.
    brief = [mcp_bridge._brief(c) for c in [*CARDS, card("e", 1)]]
    out = await server.listings_gap(brief)
    assert [d["_gap_pct"] for d in out][1] == 0
    assert out[3]["price_warning"] == "Prix symbolique"
    # What the abridged card no longer says stays empty, nothing is made up.
    assert {(d["site"], d["url"]) for d in out} == {("", "")}


async def test_a_search_ad_missing_its_url_is_still_refused():
    broken = ad("x", 1)
    del broken["url"]
    with pytest.raises(ValueError, match="url"):
        await server.listings_stats([broken])


async def test_a_flat_surface_joins_the_attributes_the_ad_already_has():
    given = ad("a", 100, surface=40, attributes={"Type de bien": "Appartement"})
    out = await server.listings_gap([given])
    assert out[0]["attributes"] == {"Type de bien": "Appartement", "surface": "40"}
    assert out[0]["_value"] == 2.5
