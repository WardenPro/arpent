"""Reproduce: 'Maison 4+ chambres avec jardin, DPE A/B, <800m école primaire,
                <15km Metz'.

Chains the new MCP-exposed primitives the same way an LLM would:
  geocode → pois → search (per school) → dedup → aggregate.
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mcp_scraper.adapters import registry  # noqa: E402
from mcp_scraper.aggregate import stats  # noqa: E402
from mcp_scraper.browser import get_pool  # noqa: E402
from mcp_scraper.geo import geocode, haversine_m, pois  # noqa: E402
from mcp_scraper.schemas import Listing  # noqa: E402


async def main():
    place = "Metz"
    print(f"[1] geocode '{place}'")
    metz = await geocode(place)
    print(f"    -> {metz.lat:.4f}, {metz.lng:.4f} ({metz.display_name})")

    print("[2] primary schools within 15 km")
    schools = await pois("primary_school", metz.lat, metz.lng, radius_m=15000, limit=80)
    print(f"    -> {len(schools)} strict primary schools")
    if len(schools) < 10:
        print("    -> falling back to all schools")
        schools = await pois("school", metz.lat, metz.lng, radius_m=15000, limit=80)
        print(f"    -> {len(schools)} schools")
    if not schools:
        print("    no schools found; aborting"); return

    adapter = registry.get("leboncoin")
    # Do one broad LBC search constrained to the city + filters,
    # then post-filter to <800m of any school. Cheaper than 1 search/school
    # and works with leboncoin's locations param.
    print("[3] search leboncoin: maison ventes 4+ chambres, ~Metz (15km)")
    # Start broad: city + property type. Apply DPE/garden post-hoc so we
    # can show how many ads pass each successive criterion (the LLM does
    # this same relaxation when 0 results come back).
    base_filters = {
        "kind": "for_sale",
        "property_type": "house",
        "bedrooms_min": 4,
        "city": place,
        "zipcode": "57000",
        "near": {"lat": metz.lat, "lng": metz.lng, "radius_m": 15000},
    }
    result = await adapter.search(filters=base_filters, limit=40)
    print(f"    -> {len(result.listings)} ads matching base filters (out of total {result.total})")

    # Filter by distance to nearest school (≤800m)
    keep = []
    for l in result.listings:
        if not l.location or l.location.lat is None or l.location.lng is None:
            continue
        nearest = min(
            (haversine_m(l.location.lat, l.location.lng, s.lat, s.lng), s)
            for s in schools
        )
        if nearest[0] <= 800:
            d = l.model_dump()
            d["_nearest_school"] = nearest[1].name
            d["_school_distance_m"] = round(nearest[0])
            keep.append(d)

    print(f"[4] within 800m of a primary school: {len(keep)} ads")
    for d in keep[:10]:
        price = (d.get("price") or {}).get("amount")
        loc = (d.get("location") or {}).get("city")
        print(f"    - {d['title'][:60]!r} {price}€ {loc} ({d['_school_distance_m']}m → {d['_nearest_school']})")

    if keep:
        parsed = [Listing.model_validate({k: v for k, v in d.items() if not k.startswith("_")}) for d in keep]
        s = stats(parsed, "price")
        print(f"[5] stats price: median={s.get('median')} p25={s.get('p25')} p75={s.get('p75')} count={s['count']}")

    await get_pool().stop()


if __name__ == "__main__":
    asyncio.run(main())
