"""`detect_underpriced_cars` end to end, with a fake marketplace and a fake quote.

No network and no browser: a stub adapter stands in for leboncoin and another
for lacentrale, so the wiring this covers is the part that breaks silently —
which reference was used, and what the external quote is allowed to do to a
score once it disagrees with the cohort.
"""
from __future__ import annotations

import math
import sys

import pytest

from arpent import scoring, store
from arpent.adapters.base import registry
from arpent.schemas import Listing, Money, SearchResult

# The market the fake fleet is drawn from.
BASE, BASE_YEAR, PER_YEAR, PER_100K = 12_000.0, 2018, 0.09, 0.25


def _price(year: int, km: int, wobble: float = 0.0) -> float:
    return BASE * math.exp(PER_YEAR * (year - BASE_YEAR)
                           - PER_100K * (km / 100_000) + wobble)


def _fleet(n: int = 40) -> list[dict]:
    """A cohort with a real depreciation curve, plus one genuine bargain."""
    rows = []
    for i in range(n):
        year = 2014 + i % 8
        km = 20_000 + (i % 19) * 12_000
        rows.append({
            "id": f"lbc-{i}", "year": year, "mileage_km": km,
            "price": round(_price(year, km, (i % 5 - 2) * 0.03)),
            "fuel": "Essence", "gearbox": "Manuelle",
        })
    # 30 % under the curve, at a mileage the cohort covers well.
    rows.append({"id": "deal", "year": 2018, "mileage_km": 60_000,
                 "price": round(_price(2018, 60_000) * 0.70),
                 "fuel": "Essence", "gearbox": "Manuelle"})
    return rows


class FakeLbc:
    """Stands in for the leboncoin adapter: returns the fleet as listings."""
    id = "leboncoin"
    description = "fake"
    domains = ("example.test",)

    async def search(self, query=None, filters=None, page=1, limit=20,
                     backend="auto") -> SearchResult:
        listings = [
            Listing(
                site=self.id, id=r["id"], url=f"https://example.test/{r['id']}",
                title=r.get("title", f"Peugeot 208 {r['year']}"),
                price=Money(amount=float(r["price"]), currency="EUR"),
                attributes={
                    "Année-modèle": str(r["year"]),
                    "Kilométrage": f"{r['mileage_km']} km",
                    "Énergie": r["fuel"],
                    "Boîte de vitesse": r["gearbox"],
                    "Marque": "Peugeot",
                    "Modèle": "208",
                },
            )
            for r in _fleet()
        ]
        return SearchResult(site=self.id, query={}, total=len(listings),
                            page=page, listings=listings)

    async def get_detail(self, url: str, backend: str = "auto") -> Listing:
        raise NotImplementedError


class FakeQuote:
    """Stands in for lacentrale. `price` is whatever the test wants the
    external reference to say."""
    def __init__(self, price):
        self.price = price
        self.calls = 0

    async def reference_price(self, **kwargs):
        self.calls += 1
        if self.price is None:
            return None
        return {"price": self.price, "source": "lacentrale",
                "kind": "asking_price", "sample_size": 12}


@pytest.fixture
def world(monkeypatch, tmp_path):
    """A fake marketplace, an empty cache, and no response caching."""
    from arpent import server

    # Put the real leboncoin adapter back afterwards: popping the id would
    # unregister it for every test that runs after this module.
    previous = registry._by_id.get("leboncoin")
    registry.register(FakeLbc())
    monkeypatch.setattr(store, "_DEFAULT_PATH", tmp_path / "listings.db")
    # The cohort pool comes from the DB in production; here the tool falls back
    # to its self-cohort, which is what an empty cache does in the field too.
    monkeypatch.setattr(server, "_cache", _NoCache())
    yield server
    if previous is not None:
        registry._by_id["leboncoin"] = previous
    else:
        registry._by_id.pop("leboncoin", None)


class _NoCache:
    async def get_or_set(self, key, fn):
        return await fn()


def _quote(monkeypatch, price):
    q = FakeQuote(price)
    import arpent.adapters.lacentrale as lc
    monkeypatch.setattr(lc, "LaCentraleAdapter", lambda: q)
    return q


async def _cohort_reference(server, monkeypatch) -> float:
    """What the tool compares the external quote against: the cohort's own
    reference at its median year and mileage.

    Read from a throwaway enriched call rather than recomputed here — the point
    of these tests is the wiring, and a reference derived twice would test the
    derivation instead.
    """
    _quote(monkeypatch, price=1_000_000)             # absurd on purpose
    out = await server.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=1, enrich=True,
    )
    return float(out["anchor"]["cohort_reference"])


@pytest.mark.asyncio
async def test_the_pool_is_priced_by_the_fitted_model(world):
    out = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=20,
    )
    assert out["reference_model"] == "hedonic"
    pm = out["price_model"]
    assert abs(pm["depreciation_per_year_pct"] - (1 - math.exp(-PER_YEAR)) * 100) < 2.5
    assert abs(pm["depreciation_per_100k_km_pct"]
               - (1 - math.exp(-PER_100K)) * 100) < 3.5
    top = out["results"][0]
    assert top["reference_model"] == "hedonic"
    assert top["expected_price"] and top["expected_range"]
    assert out["anchor"] == {"used": False}          # enrich was not asked for


@pytest.mark.asyncio
@pytest.mark.parametrize("size, model", [(8, "knn_median"), (40, "hedonic")])
async def test_map_and_tool_grade_the_same_car_against_the_same_fleet(
    world, monkeypatch, size, model,
):
    from arpent.web import ranking

    fleet = [dict(row, brand="Peugeot", model="208") for row in _fleet(size)]
    deal = fleet[-1]
    deal["title"] = "Peugeot 208 pour pièces"
    monkeypatch.setattr(sys.modules[__name__], "_fleet", lambda: fleet)
    monkeypatch.setattr(ranking, "car_pool", lambda brands: fleet)
    tool = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=-100, limit=len(fleet),
    )
    result = next(r for r in tool["results"] if r["url"].endswith("/deal"))
    mapped = ranking.score_cars_batch([deal])["deal"]
    assert result["reference_model"] == mapped["market"]["model"] == model
    for key in ("robust_z", "comparability", "confidence", "confidence_raw", "penalties"):
        assert result[key] == mapped[key]
    assert result["penalties"]
    # The tool and map intentionally round these two fields differently.
    assert mapped["score"] == pytest.approx(result["score"], abs=0.00055)
    assert mapped["decote_pct"] == pytest.approx(result["decote_pct"], abs=0.055)


@pytest.mark.asyncio
async def test_the_bargain_comes_out_on_top(world):
    out = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5,
    )
    best = out["results"][0]
    assert best["title"].startswith("Peugeot 208")
    assert best["decote_pct"] > 25 and best["robust_z"] > 3


def test_map_keeps_other_models_for_the_brand_fallback_without_fitting_them(monkeypatch):
    from arpent.web import ranking

    pool = [dict(row, brand="Peugeot", model="208") for row in _fleet(40)]
    rare = pool[-1]
    rare["model"] = "2008"
    fit = ranking.hedonic.fit_cohort

    def fit_visible(rows):
        assert all(row["model"] == "2008" for row in rows)
        return fit(rows)

    monkeypatch.setattr(ranking.hedonic, "fit_cohort", fit_visible)
    monkeypatch.setattr(ranking, "car_pool", lambda brands: pool)
    result = ranking.score_cars_batch([rare])["deal"]
    assert result["market"]["scope"] == "brand"
    assert result["market"]["n_sales"] == ranking.CAR_COHORT_K


@pytest.mark.asyncio
async def test_an_inflated_cohort_costs_confidence_not_price(world, monkeypatch):
    """The whole point of the anchor: a cohort that asks 25 % over the going
    rate learns its own inflated level, and nothing inside it can tell."""
    plain = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5,
    )
    reference = await _cohort_reference(world, monkeypatch)
    quote = _quote(monkeypatch, price=round(reference / 1.25))
    anchored = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5, enrich=True,
    )

    a = anchored["anchor"]
    assert a["used"] and a["source"] == "lacentrale"
    assert a["bias_pct"] > 15                        # the cohort asks more
    assert 0.5 <= a["confidence_factor"] < 1.0
    assert "au-dessus" in a["note"]

    before, after = plain["results"][0], anchored["results"][0]
    # The expected price is untouched: one scraped figure does not move a price.
    assert after["expected_price"] == before["expected_price"]
    assert after["decote_pct"] == before["decote_pct"]
    # The confidence in it is not.
    assert after["confidence_raw"] < before["confidence_raw"]
    assert after["score"] < before["score"]
    assert after["confidence"] == scoring.confidence_label(after["confidence_raw"])
    # And the per-listing quote still ships, as it did before.
    assert after["lacentrale_ref"] and "lacentrale_decote_pct" in after
    assert quote.calls >= 2                          # cohort + per result
    assert "_weights" not in after                   # internals stay internal


@pytest.mark.asyncio
async def test_a_cohort_that_agrees_with_the_quote_is_left_alone(world, monkeypatch):
    plain = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5,
    )
    reference = await _cohort_reference(world, monkeypatch)
    _quote(monkeypatch, price=round(reference))
    anchored = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5, enrich=True,
    )
    assert anchored["anchor"]["bias_pct"] == 0.0
    assert anchored["anchor"]["confidence_factor"] == 1.0
    assert anchored["results"][0]["score"] == plain["results"][0]["score"]


@pytest.mark.asyncio
async def test_an_unreachable_quote_leaves_the_ranking_intact(world, monkeypatch):
    plain = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5,
    )
    _quote(monkeypatch, price=None)                  # lacentrale + argus both fail
    anchored = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5, enrich=True,
    )
    assert anchored["anchor"] == {"used": False}
    assert anchored["results"][0]["score"] == plain["results"][0]["score"]


@pytest.mark.asyncio
async def test_one_unreachable_row_quote_does_not_cost_the_cohort_cross_check(
    world, monkeypatch,
):
    """The cohort-level anchor is the half worth having — it is the only thing
    that can see the cohort's own price *level*. A single row quote timing out
    used to take it, and every other row's quote, down with it."""
    reference = await _cohort_reference(world, monkeypatch)

    class FlakyQuote(FakeQuote):
        async def reference_price(self, **kwargs):
            self.calls += 1
            if self.calls == 2:                  # the first per-row lookup
                raise TimeoutError("lacentrale did not answer")
            return {"price": round(reference / 1.25), "source": "lacentrale",
                    "sample_size": 12}

    q = FlakyQuote(None)
    import arpent.adapters.lacentrale as lc
    monkeypatch.setattr(lc, "LaCentraleAdapter", lambda: q)

    out = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=0.0, limit=5, enrich=True,
    )
    a = out["anchor"]
    assert a["used"] and a["bias_pct"] > 15      # the cross-check survived
    assert a["row_quotes_failed"] == 1           # and says what it lost
    # The rows that did get a quote still carry it.
    assert any("lacentrale_ref" in r for r in out["results"])
    assert all("enrich_error" not in r for r in out["results"])


@pytest.mark.asyncio
async def test_the_response_names_the_trim_and_the_kind_of_quote(world, monkeypatch):
    """A GT Line is named on its row, and the anchor says which kind of quote it
    was checked against."""
    base_fleet = _fleet                      # captured before the module name is patched

    def titled_fleet():
        return [
            {**r, "title": f"Peugeot 208 {r['year']} GT Line"} if i % 2 else dict(r)
            for i, r in enumerate(base_fleet())
        ]

    monkeypatch.setattr(sys.modules[__name__], "_fleet", titled_fleet)
    _quote(monkeypatch, price=12_000)
    out = await world.detect_underpriced_cars(
        brand="Peugeot", model="208", min_decote_pct=-1000.0, limit=50, enrich=True,
    )

    rows = out["results"]
    assert {r["trim"] for r in rows} == {"gt line", None}
    assert "gt line" in out["price_model"]["trim_premiums_pct"]
    assert out["anchor"]["reference_kind"] == "asking_price"
    quoted = [r for r in rows if "lacentrale_ref" in r]
    assert quoted and all(r["lacentrale_kind"] == "asking_price" for r in quoted)
