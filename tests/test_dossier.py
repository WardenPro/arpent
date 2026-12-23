"""The `dossier` fan-out, offline.

Every source is replaced by a stub here on purpose: each one already has its
own tests (DVF SQL in test_web, yields in test_yields, Géorisques in the
opendata tests), and what breaks silently is the *composition* — a source that
hangs taking the dossier down with it, a basis wired to the wrong default, a
paid scrape happening when nobody asked for one.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from arpent import dossier, market, playbook


class _Poi:
    def __init__(self, d):
        self.distance_m = d


@pytest.fixture
def stubs(monkeypatch):
    """Every outside source answered instantly, and countable."""
    calls: dict[str, int] = {}

    def counted(name, fn):
        def wrapper(*a, **kw):
            calls[name] = calls.get(name, 0) + 1
            return fn(*a, **kw)
        return wrapper

    async def geocode(place, country="fr"):
        return SimpleNamespace(lat=46.31, lng=6.44, display_name="Fessy")

    async def pois(kind, lat, lng, radius_m, limit=30):
        return [_Poi(120.0), _Poi(None), _Poi(800.0)]

    async def georisques(kind, **kw):
        return {"data": [{"kind": kind, "alea": "fort"}]}

    async def dpe_search(**kw):
        return [{"etiquette_dpe": "D"}]

    async def market_stats(**kw):
        return {"commune": "Fessy", "median_price_sqm": 3_100}

    monkeypatch.setattr(dossier, "geo_geocode", counted("geocode", geocode))
    monkeypatch.setattr(dossier, "geo_pois", counted("pois", pois))
    monkeypatch.setattr(dossier, "od_georisques", counted("risks", georisques))
    monkeypatch.setattr(dossier, "dpe_search", counted("dpe", dpe_search))
    monkeypatch.setattr(dossier, "dpe_aggregate", lambda rows: {"n": len(rows)})
    monkeypatch.setattr(dossier, "ods_market_stats",
                        counted("market_stats", market_stats))
    monkeypatch.setattr(
        market, "zone_prices",
        counted("prices", lambda lat, lng, **kw: {
            "basis": market.basis_for(kw.get("property_type")),
            "n_sales": 12, "median": 118.0, "scope": "terrain à bâtir",
        }),
    )
    monkeypatch.setattr(dossier, "_cached_listings",
                        counted("cache", lambda *a, **kw: {"n": 2, "items": []}))
    return calls


def skip_the_waits(monkeypatch):
    """From here on, time only passes when nothing is left to run.

    A source that hangs reaches its deadline at once; one that answers never
    does, however slow the machine. On the real clock these tests gave the
    stubs 0.2 s, which a busy CI runner overran now and then."""
    loop = asyncio.get_running_loop()
    selector, now = loop._selector, loop.time()
    select = selector.select

    def jump(timeout=None):
        nonlocal now
        if timeout is None:
            return select(None)
        now += timeout
        return select(0)

    async def inline(fn, *args, **kw):
        return fn(*args, **kw)

    monkeypatch.setattr(selector, "select", jump)
    monkeypatch.setattr(loop, "time", lambda: now)
    monkeypatch.setattr(asyncio, "to_thread", inline)


@pytest.mark.asyncio
async def test_one_call_asks_every_free_source(stubs, monkeypatch):
    # With its INSEE code the commune also gets its rental yield.
    monkeypatch.setattr(dossier.yields, "commune_yield",
                        lambda insee, furnished: {"gross_yield_pct": 5.1})
    monkeypatch.setattr(dossier.living, "commune",
                        lambda insee, lat, lng: {"asked": (insee, lat, lng)})
    out = await dossier.build(place="Fessy", insee="74128")

    assert out["location"]["commune"] == "Fessy"
    assert set(out["sources"]) == {
        "prices", "risks", "pois", "dpe", "market_stats", "cached_listings", "yield",
        "living",
    }
    assert out["living"] == {"asked": ("74128", out["location"]["lat"], out["location"]["lng"])}
    assert all(s["ok"] for s in out["sources"].values())
    # One HTTP round-trip per risk family and per POI preset, no more.
    assert stubs["risks"] == len(dossier.RISK_KINDS)
    assert stubs["pois"] == len(dossier.POI_KINDS)
    assert set(out["risks"]) == set(dossier.RISK_KINDS)
    assert out["risks"]["rga"] == {"n": 1, "first": {"kind": "rga",
                                                    "alea": "fort"}}
    assert out["pois"]["supermarket"] == {"n": 3, "nearest_m": 120}
    assert out["dpe"] == {"n": 1}


@pytest.mark.asyncio
async def test_each_risk_family_gets_the_one_locator_it_accepts(monkeypatch):
    """Géorisques answers 400 when a commune table is also sent a point (and
    the reverse): the dossier showed four families out of six as failed."""
    sent: dict[str, dict] = {}

    async def georisques(kind, **kw):
        sent[kind] = kw
        return {"data": []}

    monkeypatch.setattr(dossier, "od_georisques", georisques)
    await dossier._risks("74128", 46.31, 6.44, 1500)

    for kind in dossier.RISK_BY_POINT:
        assert "code_insee" not in sent[kind]
        assert (sent[kind]["lat"], sent[kind]["lng"], sent[kind]["rayon_m"]) == (46.31, 6.44, 1500)
    for kind in set(dossier.RISK_KINDS) - dossier.RISK_BY_POINT:
        assert sent[kind]["code_insee"] == "74128"
        assert "lat" not in sent[kind] and "rayon_m" not in sent[kind]


@pytest.mark.asyncio
async def test_a_commune_family_without_insee_says_so(stubs):
    out = await dossier.build(place="Fessy")

    assert stubs["risks"] == len(dossier.RISK_BY_POINT)
    assert "code INSEE" in out["risks"]["radon"]["error"]
    assert out["risks"]["rga"]["n"] == 1


@pytest.mark.asyncio
async def test_guard_takes_its_own_deadline():
    async def slow():
        await asyncio.sleep(1)

    assert await dossier._guard("x", slow(), timeout_s=0.01) == ("x", None, "timeout after 0s")


@pytest.mark.asyncio
async def test_nothing_is_scraped_unless_asked(stubs, monkeypatch):
    async def boom(*a, **kw):
        raise AssertionError("the dossier must not spend a scrape by default")

    monkeypatch.setattr(dossier, "_live_search", boom)
    out = await dossier.build(place="Fessy")
    assert "live_listings" not in out
    assert out["cost"].startswith("0")


@pytest.mark.asyncio
async def test_scrape_true_is_the_only_paid_branch(stubs, monkeypatch):
    async def live(where, property_type, kind, limit, furnished=None):
        return {"n": 1, "items": [{"title": "terrain 800 m²"}]}

    monkeypatch.setattr(dossier, "_live_search", live)
    out = await dossier.build(place="Fessy", scrape=True)
    assert out["live_listings"]["n"] == 1
    assert "leboncoin" in out["cost"]


@pytest.mark.asyncio
async def test_one_source_failing_costs_only_its_own_block(stubs, monkeypatch):
    async def broken(**kw):
        raise RuntimeError("ADEME 502")

    monkeypatch.setattr(dossier, "dpe_search", broken)
    out = await dossier.build(place="Fessy")

    assert out["sources"]["dpe"] == {"ok": False,
                                     "error": "RuntimeError: ADEME 502"}
    assert "dpe" not in out
    # Everything else still shipped.
    assert out["sources"]["prices"]["ok"] and out["prices"]["n_sales"] == 12
    assert out["sources"]["risks"]["ok"]


@pytest.mark.asyncio
async def test_a_hanging_source_does_not_hold_the_dossier(stubs, monkeypatch):
    async def forever(**kw):
        await asyncio.sleep(3600)

    skip_the_waits(monkeypatch)
    monkeypatch.setattr(dossier, "ods_market_stats", forever)
    out = await dossier.build(place="Fessy")
    assert out["sources"]["market_stats"]["ok"] is False
    assert "timeout" in out["sources"]["market_stats"]["error"]


@pytest.mark.asyncio
async def test_land_is_priced_on_the_land_basis(stubs):
    out = await dossier.build(place="Fessy", property_type="land")
    assert out["basis"] == market.LAND
    assert out["unit"] == "€/m² de terrain"
    assert out["prices"]["basis"] == market.LAND
    assert out["surface_assumed"] == dossier.DEFAULT_SURFACE[market.LAND]
    # And the caveats that decide a land purchase come first.
    notes = " ".join(out["read_this_first"])
    assert "constructibilité NON vérifiée" in notes
    assert "cadastre" in notes and "PLU" in notes


@pytest.mark.asyncio
async def test_a_parking_is_priced_whole(stubs):
    out = await dossier.build(place="Fessy", property_type="parking")
    assert out["basis"] == market.UNIT and out["unit"] == "€"
    assert out["surface_assumed"] is None
    assert "prix entier" in " ".join(out["read_this_first"])


# ---------- the surface the prices are bounded on ----------


def _capture_prices(monkeypatch, reply: dict) -> dict:
    """Swap zone_prices for one that records its keyword arguments."""
    seen: dict = {}

    def prices(lat, lng, **kw):
        seen.update(kw)
        return reply

    monkeypatch.setattr(market, "zone_prices", prices)
    return seen


@pytest.mark.asyncio
async def test_an_asked_surface_reaches_the_price_block(stubs, monkeypatch):
    seen = _capture_prices(monkeypatch, {
        "basis": market.BUILT, "n_sales": 12, "usable": True,
        "surface_target": 120.0, "surface_filtered": True,
    })
    out = await dossier.build(place="Fessy", surface=120)
    assert seen["surface"] == 120
    assert out["prices_bounded_on_m2"] == 120.0
    assert not any("trop peu de ventes" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_the_default_surface_labels_the_prices_without_bounding_them(stubs, monkeypatch):
    seen = _capture_prices(monkeypatch, {
        "basis": market.BUILT, "n_sales": 99, "usable": True,
        "surface_target": None, "surface_filtered": False,
    })
    out = await dossier.build(place="Fessy")
    assert seen.get("surface") is None
    assert out["surface_assumed"] == dossier.DEFAULT_SURFACE[market.BUILT]
    assert out["prices_bounded_on_m2"] is None
    assert not any("trop peu de ventes" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_a_band_dropped_for_lack_of_sales_is_said_in_french(stubs, monkeypatch):
    _capture_prices(monkeypatch, {
        "basis": market.BUILT, "n_sales": 15, "usable": True,
        "surface_target": 120.0, "surface_filtered": False,
    })
    out = await dossier.build(place="Fessy", surface=120)
    assert out["prices_bounded_on_m2"] is None
    assert any("trop peu de ventes entre 72 et 168 m² : prix sur toutes surfaces" in n
               for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_a_parking_passes_the_surface_on_but_has_nothing_to_bound(stubs, monkeypatch):
    seen = _capture_prices(monkeypatch, {
        "basis": market.UNIT, "n_sales": 8, "usable": True,
        "surface_target": None, "surface_filtered": False,
    })
    out = await dossier.build(place="Fessy", property_type="parking", surface=12)
    assert seen["surface"] == 12
    assert out["prices_bounded_on_m2"] is None
    assert not any("trop peu de ventes" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_dvf_versus_asked_prices_is_always_said(stubs):
    out = await dossier.build(place="Fessy", property_type="apartment")
    assert any("ventes signées" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_a_postal_code_goes_through_insee_not_the_geocoder(stubs, monkeypatch):
    async def from_postal(cp):
        return [{"code_insee": "74119", "nom_commune": "Fessy"},
                {"code_insee": "74999", "nom_commune": "Lully"}]

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier.yields, "commune_yield",
                        lambda **kw: {"gross_yield_pct": 5.1})
    out = await dossier.build(place="74890")

    assert out["location"]["insee"] == "74119"
    assert out["location"]["commune"] == "Fessy"
    assert out["location"]["also_matching"] == ["Lully"]
    # An INSEE code is what unlocks the yield block.
    assert out["yield"] == {"gross_yield_pct": 5.1}
    # And the ambiguity is stated rather than resolved silently.
    assert any("plusieurs communes" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_an_unlocatable_place_says_so_instead_of_guessing(monkeypatch):
    async def nothing(place, country="fr"):
        return None

    monkeypatch.setattr(dossier, "geo_geocode", nothing)
    out = await dossier.build(place="Zzzz")
    assert "could not locate" in out["error"] and out["hint"]


@pytest.mark.asyncio
async def test_coordinates_skip_the_geocoder_entirely(stubs):
    out = await dossier.build(lat=46.31, lng=6.44)
    assert "geocode" not in stubs
    assert out["location"]["lat"] == 46.31


@pytest.mark.asyncio
async def test_the_mcp_tool_is_wired_to_the_builder(stubs):
    """The tool the model actually calls, not just the module behind it."""
    from arpent import server

    out = await server.dossier(place="Fessy", property_type="land")
    assert out["basis"] == market.LAND and out["sources"]["prices"]["ok"]

    tools = {t.name: t for t in await server.mcp.list_tools()}
    assert "dossier" in tools and "guide" in tools
    # The description is what routes the model, so it has to carry the two
    # facts that decide whether it gets called at all.
    desc = tools["dossier"].description
    assert "Start here" in desc
    assert "scrape=True" in desc


@pytest.mark.asyncio
async def test_the_guide_tool_serves_the_playbooks():
    from arpent import server

    assert (await server.guide("terrains"))["intent"] == "terrain"
    assert sorted((await server.guide())["intents"]) == sorted(playbook.playbooks())


# ---------- the routing text itself ----------


@pytest.mark.parametrize("asked, expected", [
    ("terrain", "terrain"),
    ("des terrains constructibles à Fessy", "terrain"),
    ("land", "terrain"),
    ("Parcelle", "terrain"),
    ("maison", "logement"),
    ("appartement 3 pièces", "logement"),
    ("rendement locatif", "location"),
    ("voiture d'occasion", "voiture"),
    ("comparer deux quartiers", "zone"),
    ("météo de mars", None),
    # Punctuation, and the start of a longer word.
    ("terrain?", "terrain"),
    ("parcelles inconstructibles", "terrain"),
    ("Véhicules", "voiture"),
    ("une colocation", "location"),
    # « auto » and « car » inside another word name no car.
    ("autour de Nancy", None),
    ("autorisation d'urbanisme", None),
    ("autoroute", None),
    ("carrelage", None),
    ("la carte", "zone"),
    # Whole words do.
    ("une auto", "voiture"),
    ("automobiles", "voiture"),
    ("car", "voiture"),
    ("used car", "voiture"),
    ("Occasion", "voiture"),
    # In a sentence, « car » and « occasion » are ordinary French…
    ("une bonne occasion à Lyon", None),
    ("trop cher car mal placé", None),
    ("maison car trop petit", "logement"),
    ("une occasion : des terrains", "terrain"),
    # … unless something else says it is a vehicle.
    ("Peugeot 208 d'occasion", "voiture"),
    ("occasion diesel", "voiture"),
])
@pytest.mark.parametrize("cars_setting", ["0", "1"])
def test_intents_resolve_the_way_a_user_types_them(asked, expected, cars_setting, monkeypatch):
    monkeypatch.setenv("ARPENT_CARS", cars_setting)
    assert playbook.resolve(asked) == expected


def test_an_unknown_intent_returns_the_index_rather_than_an_error():
    out = playbook.guide("météo de mars")
    assert out["unrecognised"] == "météo de mars"
    assert sorted(out["intents"]) == sorted(playbook.playbooks())
    assert "dossier" in out["how_to_use"]


def test_a_playbook_names_the_tool_it_wants_called():
    out = playbook.guide("terrain")
    assert out["intent"] == "terrain"
    assert "dossier(" in out["playbook"]
    assert 'property_type="land"' in out["playbook"]
    assert "certificat" in out["playbook"] and "urbanisme" in out["playbook"]
    assert "terrain" not in out["other_intents"]


@pytest.mark.usefixtures("cars_on")
def test_the_server_instructions_carry_the_pitfalls():
    txt = playbook.instructions()
    assert '`dossier`' in txt
    assert 'kind="car"' in txt            # the one that silently returns nothing
    assert "property_type" in txt         # the basis pitfall
    assert "null" in txt                  # "no score" is not "no bargain"
    for intent in playbook.PLAYBOOKS:
        assert intent in txt


def test_every_playbook_is_reachable_from_the_instructions():
    for intent, text in playbook.PLAYBOOKS.items():
        assert playbook.resolve(intent) == intent
        assert text.startswith("# ")


def test_the_terrain_playbook_says_when_to_call_the_parcel_tool():
    text = playbook.guide("terrain")["playbook"]
    assert "parcel(" in text
    assert "point exact" in text and "annonce" in text  # never the ad's blurred point


# ---------- land: the parcel block, at the caller's exact point only ----------

@pytest.fixture
def parcel_answers(monkeypatch):
    """The cadastre and the zoning, answered from memory and counted."""
    from arpent import parcel as parcel_mod

    calls = {"parcel_at": 0, "zone_layers": 0}

    async def parcel_at(lat, lng):
        calls["parcel_at"] += 1
        return {"idu": "74119000AB0123", "code_insee": "74119", "commune": "Fessy",
                "section": "AB", "numero": "0123", "contenance_m2": 900}

    # The zone layers, not `zoning_at`: `land_report` asks them in parallel with
    # the parcel and only falls back to the RNU check when they find nothing.
    async def zone_layers(lat, lng):
        calls["zone_layers"] += 1
        return {"document": "PLU", "zone": "1AUh", "zone_type": "AUc",
                "label_long": "Zone à urbaniser ouverte", "approved": "2019-05-12",
                "constructibility": "à urbaniser",
                "explanation": "Zone à urbaniser ouverte (AUc) : constructible sous "
                               "conditions d'aménagement."}

    monkeypatch.setattr(parcel_mod, "parcel_at", parcel_at)
    monkeypatch.setattr(parcel_mod, "_zone_layers", zone_layers)
    return calls


@pytest.mark.asyncio
async def test_a_land_at_an_exact_point_gets_its_parcel_and_zoning(stubs, parcel_answers):
    out = await dossier.build(lat=46.31, lng=6.44, property_type="land")

    assert out["sources"]["parcel"] == {"ok": True}
    assert out["parcel"]["parcel"]["idu"] == "74119000AB0123"
    assert out["parcel"]["zoning"]["zone"] == "1AUh"
    # No announced area was given, so nothing is checked against the cadastre:
    # the pricing default of 700 m² must not pass for an announcement.
    assert "surface_check" not in out["parcel"]
    assert parcel_answers == {"parcel_at": 1, "zone_layers": 1}
    notes = " ".join(out["read_this_first"])
    assert "1AUh" in notes and "certificat d'urbanisme" in notes
    assert "aucun PLU" not in notes


@pytest.mark.asyncio
async def test_an_announced_area_is_checked_against_the_parcel(stubs, parcel_answers):
    out = await dossier.build(lat=46.31, lng=6.44, property_type="land", surface=150)

    assert out["parcel"]["surface_check"]["verdict"] == "annonce plus petite que la parcelle"
    assert any("pas du cadastre" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_a_geocoded_commune_is_never_looked_up_in_the_cadastre(stubs, parcel_answers):
    out = await dossier.build(place="Fessy", property_type="land")

    assert parcel_answers == {"parcel_at": 0, "zone_layers": 0}
    assert "non exact" in out["parcel"]["skipped"]
    assert "parcel" not in out["sources"]
    assert "constructibilité NON vérifiée" in " ".join(out["read_this_first"])


@pytest.mark.asyncio
async def test_a_latitude_alone_is_not_an_exact_point(stubs, parcel_answers):
    out = await dossier.build(place="Fessy", lat=46.31, property_type="land")

    assert parcel_answers == {"parcel_at": 0, "zone_layers": 0}
    assert "skipped" in out["parcel"]


@pytest.mark.asyncio
async def test_a_house_never_gets_a_parcel_block(stubs, parcel_answers):
    out = await dossier.build(lat=46.31, lng=6.44)

    assert "parcel" not in out and "parcel" not in out["sources"]
    assert parcel_answers == {"parcel_at": 0, "zone_layers": 0}


@pytest.mark.asyncio
async def test_a_failing_cadastre_costs_only_the_parcel_block(stubs, monkeypatch):
    from arpent import parcel as parcel_mod

    # The HTTP layer itself is broken, not one lookup: the parcel and the zone
    # layers go out in parallel, so stubbing only `parcel_at` would let the zone
    # requests reach the network.
    async def broken(path, params):
        raise RuntimeError("API Carto 500")

    monkeypatch.setattr(parcel_mod, "_features", broken)
    out = await dossier.build(lat=46.31, lng=6.44, property_type="land")

    assert out["sources"]["parcel"] == {"ok": False, "error": "RuntimeError: API Carto 500"}
    assert "parcel" not in out
    assert out["sources"]["prices"]["ok"]
    # Without an answer the note keeps the unverified wording.
    assert "constructibilité NON vérifiée" in " ".join(out["read_this_first"])


# ====================================================================
# Régression : isolement des sources, `sources`, base de prix.
# ====================================================================

@pytest.fixture
def fessy_insee(monkeypatch):
    """Fessy par son code postal : les familles communales de Géorisques
    (sismicité, radon, CatNat, AZI) ne répondent qu'avec un code INSEE."""
    async def from_postal(cp):
        return [{"code_insee": "74119", "nom_commune": "Fessy"}]

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier.yields, "commune_yield", lambda **kw: {})
    return "74890"


@pytest.mark.asyncio
async def test_one_risk_family_failing_costs_only_that_family(stubs, monkeypatch, fessy_insee):
    async def georisques(kind, **kw):
        if kind == "azi":
            raise RuntimeError("Géorisques 502")
        return {"data": [{"kind": kind}]}

    monkeypatch.setattr(dossier, "od_georisques", georisques)
    out = await dossier.build(place=fessy_insee)
    assert out["sources"]["risks"] == {"ok": True}
    assert out["risks"]["azi"] == {"error": "RuntimeError: Géorisques 502"}
    for kind in set(dossier.RISK_KINDS) - {"azi"}:
        assert out["risks"][kind] == {"n": 1, "first": {"kind": kind}}


@pytest.mark.asyncio
async def test_one_risk_family_hanging_times_out_alone(stubs, monkeypatch, fessy_insee):
    """Le bloc « risks » et chacune de ses familles avaient le même délai : une
    famille qui pendait faisait expirer le bloc avant elle, et les cinq qui
    avaient répondu étaient perdues."""
    async def georisques(kind, **kw):
        if kind == "radon":
            await asyncio.sleep(3600)
        return {"data": []}

    skip_the_waits(monkeypatch)
    monkeypatch.setattr(dossier, "od_georisques", georisques)
    out = await dossier.build(place=fessy_insee)
    assert out["sources"]["risks"] == {"ok": True}
    assert out["risks"]["radon"] == {"error": "timeout after 12s"}
    for kind in set(dossier.RISK_KINDS) - {"radon"}:
        assert out["risks"][kind] == {"n": 0, "first": None}


@pytest.mark.asyncio
async def test_one_poi_family_hanging_times_out_alone(stubs, monkeypatch):
    async def pois(kind, lat, lng, radius_m, limit=30):
        if kind == "train_station":
            await asyncio.sleep(3600)
        return [_Poi(300.0)]

    skip_the_waits(monkeypatch)
    monkeypatch.setattr(dossier, "geo_pois", pois)
    out = await dossier.build(place="Fessy")
    assert out["sources"]["pois"] == {"ok": True}
    assert out["pois"]["train_station"] == {"error": "timeout after 12s"}
    for kind in set(dossier.POI_KINDS) - {"train_station"}:
        assert out["pois"][kind] == {"n": 1, "nearest_m": 300}


def test_a_fanout_block_outlives_its_families():
    """Le délai du bloc doit dépasser strictement celui de ses familles."""
    assert dossier.FANOUT_TIMEOUT_FACTOR > 1
    assert {"risks", "pois"} <= dossier.FANOUT_BLOCKS


@pytest.mark.asyncio
async def test_a_block_that_hangs_as_a_whole_still_times_out(stubs, monkeypatch):
    """Le délai plus long des blocs en éventail reste un délai : un bloc qui
    pend en entier (et non une famille) finit en erreur, le reste sort."""
    async def hung(*a, **kw):
        await asyncio.sleep(3600)

    skip_the_waits(monkeypatch)
    monkeypatch.setattr(dossier, "_pois", hung)
    out = await dossier.build(place="Fessy")
    assert out["sources"]["pois"] == {"ok": False, "error": "timeout after 24s"}
    assert out["sources"]["risks"] == {"ok": True}


@pytest.mark.asyncio
async def test_guard_reads_the_timeout_at_call_time(monkeypatch):
    async def slow():
        await asyncio.sleep(1)

    monkeypatch.setattr(dossier, "TIMEOUT_S", 0.01)
    assert await dossier._guard("x", slow()) == ("x", None, "timeout after 0s")


@pytest.mark.asyncio
async def test_a_hanging_risk_family_never_costs_the_other_blocks(stubs, monkeypatch):
    """Quoi qu'il advienne du bloc « risks », les autres blocs du dossier sortent."""
    async def georisques(kind, **kw):
        if kind == "radon":
            await asyncio.sleep(3600)
        return {"data": []}

    skip_the_waits(monkeypatch)
    monkeypatch.setattr(dossier, "od_georisques", georisques)
    out = await dossier.build(place="Fessy")
    for block in ("pois", "prices", "dpe", "market_stats", "cached_listings"):
        assert out["sources"][block] == {"ok": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("payload,n,first", [
    ({"data": [{"a": 1}, {"a": 2}]}, 2, {"a": 1}),
    ({"results": [{"b": 1}]}, 1, {"b": 1}),
    ({"data": [], "results": 0}, 0, None),         # pagination Géorisques sans ligne
    ({"data": "pas une liste"}, 0, None),
    ({}, 0, None),
    (None, 0, None),
    # /rga ne pagine pas : un objet plat pour le point (réponse réelle, cf.
    # test_environs). Il donnait n=0 et le bloc argiles restait muet.
    ({"codeExposition": "3", "exposition": "Exposition forte"}, 1,
     {"codeExposition": "3", "exposition": "Exposition forte"}),
    ({"codeExposition": "0", "exposition": "Pas d'exposition"}, 1,
     {"codeExposition": "0", "exposition": "Pas d'exposition"}),
])
async def test_risk_payload_shapes(stubs, monkeypatch, payload, n, first):
    async def georisques(kind, **kw):
        return payload

    monkeypatch.setattr(dossier, "od_georisques", georisques)
    out = await dossier.build(place="Fessy")
    assert out["risks"]["rga"] == {"n": n, "first": first}


@pytest.mark.asyncio
async def test_risk_calls_carry_the_point_or_the_insee(stubs, monkeypatch, fessy_insee):
    seen = []

    async def georisques(kind, **kw):
        seen.append((kind, kw))
        return {"data": []}

    monkeypatch.setattr(dossier, "od_georisques", georisques)
    await dossier.build(place=fessy_insee, radius_m=900)
    assert [k for k, _ in seen] == list(dossier.RISK_KINDS)
    # Un seul localisant par famille : Géorisques répond 400 quand il reçoit les deux.
    for kind, kw in seen:
        if kind in dossier.RISK_BY_POINT:
            assert kw == {"lat": 46.31, "lng": 6.44, "rayon_m": 900, "limit": 20}
        else:
            assert kw == {"code_insee": "74119", "limit": 20}


@pytest.mark.asyncio
async def test_one_poi_kind_failing_costs_only_that_kind(stubs, monkeypatch):
    async def pois(kind, lat, lng, radius_m, limit=30):
        if kind == "train_station":
            raise RuntimeError("all Overpass mirrors failed")
        return [_Poi(300.4)]

    monkeypatch.setattr(dossier, "geo_pois", pois)
    out = await dossier.build(place="Fessy")
    assert out["pois"]["train_station"] == {"error": "RuntimeError: all Overpass mirrors failed"}
    assert out["pois"]["doctor"] == {"n": 1, "nearest_m": 300}
    assert out["sources"]["pois"] == {"ok": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("found,expected", [
    ([], {"n": 0, "nearest_m": None}),
    ([_Poi(None), _Poi(0.0)], {"n": 2, "nearest_m": None}),
    ([_Poi(999.6), _Poi(1500.0)], {"n": 2, "nearest_m": 1000}),
])
async def test_poi_summary_shapes(stubs, monkeypatch, found, expected):
    async def pois(kind, lat, lng, radius_m, limit=30):
        return found

    monkeypatch.setattr(dossier, "geo_pois", pois)
    out = await dossier.build(place="Fessy")
    assert out["pois"]["supermarket"] == expected


@pytest.mark.asyncio
async def test_every_source_failing_still_returns_a_dossier(stubs, monkeypatch):
    async def broken(*a, **kw):
        raise RuntimeError("down")

    def broken_sync(*a, **kw):
        raise OSError("no file")

    for name in ("od_georisques", "geo_pois", "dpe_search", "ods_market_stats"):
        monkeypatch.setattr(dossier, name, broken)
    monkeypatch.setattr(market, "zone_prices", broken_sync)
    monkeypatch.setattr(dossier, "_cached_listings", broken_sync)
    out = await dossier.build(lat=46.31, lng=6.44)

    assert out["sources"]["prices"] == {"ok": False, "error": "OSError: no file"}
    assert out["sources"]["cached_listings"]["ok"] is False
    assert out["sources"]["dpe"] == {"ok": False, "error": "RuntimeError: down"}
    assert out["sources"]["market_stats"]["ok"] is False
    # Risques et POI tombent famille par famille, le bloc lui-même répond. Sans
    # code INSEE, les familles communales n'appellent même pas Géorisques.
    for kind, v in out["risks"].items():
        if kind in dossier.RISK_BY_POINT:
            assert v == {"error": "RuntimeError: down"}
        else:
            assert v["error"].startswith("ValueError: ") and "INSEE" in v["error"]
    assert all(v == {"error": "RuntimeError: down"} for v in out["pois"].values())
    assert out["prices_bounded_on_m2"] is None
    assert out["cost"].startswith("0")
    assert any("ventes signées" in n for n in out["read_this_first"])


@pytest.mark.asyncio
async def test_sources_lists_every_block_and_only_those(stubs, monkeypatch):
    async def from_postal(cp):
        return [{"code_insee": "74119", "nom_commune": "Fessy"}]

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier.yields, "commune_yield", lambda **kw: {"gross_yield_pct": 4})
    monkeypatch.setattr(dossier.living, "commune", lambda *a: {"score": 66})
    out = await dossier.build(place="74890")
    blocks = {"prices", "risks", "pois", "dpe", "market_stats", "cached_listings", "yield",
              "living"}
    assert set(out["sources"]) == blocks
    assert blocks <= set(out)


@pytest.mark.asyncio
async def test_a_failing_yield_costs_only_its_block(stubs, monkeypatch):
    def broken(**kw):
        raise ValueError("insee or city is required")

    monkeypatch.setattr(dossier.yields, "commune_yield", broken)
    out = await dossier.build(lat=46.31, lng=6.44, insee="74119")
    assert out["sources"]["yield"] == {"ok": False, "error": "ValueError: insee or city is required"}
    assert "yield" not in out
    assert out["sources"]["prices"]["ok"]


@pytest.mark.asyncio
async def test_without_an_insee_there_is_no_yield_block(stubs, monkeypatch):
    def never(**kw):
        raise AssertionError("no INSEE, no yield call")

    monkeypatch.setattr(dossier.yields, "commune_yield", never)
    out = await dossier.build(place="Fessy")
    assert "yield" not in out["sources"] and "yield" not in out


@pytest.mark.asyncio
@pytest.mark.parametrize("ptype,basis,unit,surface", [
    ("house", market.BUILT, "€/m²", 90.0),
    ("apartment", market.BUILT, "€/m²", 90.0),
    ("land", market.LAND, "€/m² de terrain", 700.0),
    ("parking", market.UNIT, "€", None),
    ("other", market.BUILT, "€/m²", 90.0),
    ("castle", market.BUILT, "€/m²", 90.0),     # inconnu : base bâtie par défaut
])
async def test_property_type_decides_the_basis_unit_and_default_surface(
        stubs, monkeypatch, ptype, basis, unit, surface):
    seen = _capture_prices(monkeypatch, {"basis": basis})
    out = await dossier.build(place="Fessy", property_type=ptype)
    assert (out["basis"], out["unit"], out["surface_assumed"]) == (basis, unit, surface)
    assert out["property_type"] == ptype
    assert seen["property_type"] == ptype
    assert seen["surface"] is None and seen["radius_m"] == float(dossier.DEFAULT_RADIUS_M)


@pytest.mark.asyncio
@pytest.mark.parametrize("ptype,cache_type", [
    ("house", None), ("apartment", None), ("land", "land"), ("parking", "parking"),
])
async def test_the_cache_is_filtered_on_type_only_off_the_built_basis(
        stubs, monkeypatch, ptype, cache_type):
    seen = {}

    def cached(lat, lng, radius_m, property_type, kind, limit, furnished):
        seen.update(property_type=property_type, kind=kind, limit=limit, radius_m=radius_m)
        return {"n": 0, "items": []}

    monkeypatch.setattr(dossier, "_cached_listings", cached)
    await dossier.build(place="Fessy", property_type=ptype, kind="for_rent", limit=7)
    assert seen == {"property_type": cache_type, "kind": "for_rent", "limit": 7,
                    "radius_m": dossier.DEFAULT_RADIUS_M}


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", [0, -5, None])
async def test_a_null_or_negative_surface_is_not_an_asked_surface(stubs, monkeypatch, surface):
    seen = _capture_prices(monkeypatch, {"basis": market.BUILT})
    out = await dossier.build(place="Fessy", surface=surface)
    assert seen["surface"] is None
    assert out["prices_bounded_on_m2"] is None


@pytest.mark.asyncio
async def test_dpe_and_market_stats_get_the_commune(stubs, monkeypatch):
    seen = {}

    async def dpe(**kw):
        seen["dpe"] = kw
        return []

    async def stats(**kw):
        seen["stats"] = kw
        return None

    async def from_postal(cp):
        return [{"code_insee": "74119", "nom_commune": "Fessy"}]

    monkeypatch.setattr(dossier, "dpe_search", dpe)
    monkeypatch.setattr(dossier, "ods_market_stats", stats)
    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier.yields, "commune_yield", lambda **kw: {})
    out = await dossier.build(place="74890", property_type="apartment")
    assert seen["dpe"] == {"commune": "Fessy", "code_postal": "74890", "limit": 200}
    assert seen["stats"] == {"commune": "Fessy", "property_type": "apartment"}
    # Une source qui répond None est une réponse : bloc présent, valeur nulle.
    assert out["sources"]["market_stats"] == {"ok": True} and out["market_stats"] is None


@pytest.mark.asyncio
async def test_a_pydantic_payload_is_dumped(stubs, monkeypatch):
    from pydantic import BaseModel

    class Stats(BaseModel):
        commune: str
        median: float

    async def stats(**kw):
        return Stats(commune="Fessy", median=3100.0)

    monkeypatch.setattr(dossier, "ods_market_stats", stats)
    out = await dossier.build(place="Fessy")
    assert out["market_stats"] == {"commune": "Fessy", "median": 3100.0}


# ---------- _resolve_place ----------

@pytest.mark.asyncio
async def test_a_postal_code_without_commune_falls_back_to_the_geocoder(monkeypatch):
    asked = []

    async def from_postal(cp):
        return []

    async def geocode(place, country="fr"):
        asked.append(place)
        return SimpleNamespace(lat=1.0, lng=2.0, display_name="Quelque part")

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier, "geo_geocode", geocode)
    where = await dossier._resolve_place("99999", None, None, None)
    assert asked == ["99999"]
    assert where["postal_code"] == "99999" and where["insee"] is None
    assert (where["lat"], where["lng"], where["source"]) == (1.0, 2.0, "geocode")


@pytest.mark.asyncio
async def test_an_explicit_insee_wins_over_the_postal_lookup(monkeypatch):
    async def from_postal(cp):
        return [{"code_insee": "74119", "nom_commune": "Fessy"}]

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    where = await dossier._resolve_place("74890", 46.3, 6.4, "74999")
    assert where["insee"] == "74999"
    assert where["commune"] == "Fessy" and where["also_matching"] == []
    assert (where["lat"], where["lng"]) == (46.3, 6.4)


@pytest.mark.asyncio
@pytest.mark.parametrize("place", ["7489", "748901", "74 890", "Fessy 74890"])
async def test_only_a_bare_five_digit_place_is_a_postal_code(monkeypatch, place):
    async def from_postal(cp):
        raise AssertionError("not a postal code")

    async def geocode(p, country="fr"):
        return SimpleNamespace(lat=1.0, lng=2.0, display_name=p)

    monkeypatch.setattr(dossier, "insee_from_postal", from_postal)
    monkeypatch.setattr(dossier, "geo_geocode", geocode)
    where = await dossier._resolve_place(place, None, None, None)
    assert where["postal_code"] is None and where["source"] == "geocode"


# ---------- _live_search ----------

@pytest.mark.asyncio
@pytest.mark.parametrize("where,kind,expected", [
    ({"postal_code": "74890", "commune": "Fessy"}, None,
     {"kind": "for_sale", "property_type": "land", "zipcode": "74890"}),
    ({"commune": "Fessy"}, "for_rent",
     {"kind": "for_rent", "property_type": "land", "city": "Fessy"}),
    ({}, "for_sale", {"kind": "for_sale", "property_type": "land"}),
])
async def test_live_search_scopes_the_paid_page(monkeypatch, where, kind, expected):
    from arpent import search_index
    from arpent.adapters import registry

    asked = {}
    listing = SimpleNamespace(title="Terrain", url="https://x/1",
                              price=SimpleNamespace(amount=55_000))
    no_price = SimpleNamespace(title="Terrain 2", url="https://x/2", price=None)

    class Adapter:
        async def search(self, filters, limit):
            asked.update(filters=filters, limit=limit)
            return SimpleNamespace(listings=[listing, no_price])

    async def index(sr, filters):
        asked["indexed"] = filters

    monkeypatch.setattr(registry, "get", lambda name: Adapter())
    monkeypatch.setattr(search_index, "index", index)
    out = await dossier._live_search(where, "land", kind, 5)
    assert asked["filters"] == expected and asked["indexed"] == expected
    assert asked["limit"] == 5
    assert out == {"n": 2, "items": [
        {"title": "Terrain", "url": "https://x/1", "price": 55_000},
        {"title": "Terrain 2", "url": "https://x/2", "price": None},
    ]}
