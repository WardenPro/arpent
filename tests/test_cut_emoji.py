"""An emoji cut in two by a site (a title truncated by its JavaScript) leaves
half of a character in the text `json.loads` returns. Nothing can write it in
UTF-8: it must not cost the ads of the same page, nor the answer that has them."""
from __future__ import annotations

import json
from typing import Any

import pytest
from hypothesis import example, given, strategies as st

from arpent import server, store
from arpent.adapters import registry
from arpent.adapters.leboncoin import listing_from_ad
from arpent.schemas import Listing, Location, Money, SearchResult, Seller

# As it travels: the escapes are for `json.loads` to read, not for Python.
CUT = r"Belle maison \ud83d"
WHOLE = r"Vue mer \ud83c\udf0a"


def _ad(list_id: int, subject: str, **more: str) -> dict[str, Any]:
    words = ", ".join(f'"{k}": "{v}"' for k, v in {"subject": subject, **more}.items())
    return json.loads(f'{{"list_id": {list_id}, "price": [100000], {words}}}')


def _listings() -> list[Listing]:
    cut = _ad(1, CUT, body=r"Un \udc00jardin", url=r"https://www.leboncoin.fr/ad/1\ud83d")
    cut["images"] = {"urls": [json.loads(r'"https://img.invalid/a\ud83d.jpg"')]}
    cut["location"] = {"city": json.loads(r'"Nancy\ud83d"'), "zipcode": "54000"}
    cut["attributes"] = [{"key_label": json.loads(r'"Expo\ud83d"'),
                          "value_label": json.loads(r'"Sud\ud83d"')}]
    found = [listing_from_ad(cut), listing_from_ad(_ad(2, WHOLE))]
    return [lst for lst in found if lst is not None]


def test_a_cut_emoji_loses_no_ad_of_the_batch(tmp_path):
    path = tmp_path / "listings.db"

    stats = store.upsert_listings([(lst, {"kind": "for_sale"}) for lst in _listings()], path=path)

    assert stats["inserted"] == 2
    with store.reading(path) as conn:
        cut, whole = conn.execute("SELECT * FROM listings ORDER BY id").fetchall()
    assert cut["title"] == "Belle maison "
    assert cut["description"] == "Un jardin"
    assert cut["url"] == "https://www.leboncoin.fr/ad/1"
    assert cut["city"] == "Nancy"
    assert json.loads(cut["images"]) == ["https://img.invalid/a.jpg"]
    assert whole["title"] == "Vue mer \U0001f30a"


def test_the_attributes_are_written_too():
    assert _listings()[0].attributes["Expo"] == "Sud"


@pytest.mark.parametrize("filters", [
    {"kind": "for_sale", "city": "Nancy"},  # kept for the next search of the area
    {},  # no area: answered by the live search alone
])
async def test_the_search_tool_answers_with_a_cut_emoji(monkeypatch, filters):
    class Site:
        async def search(self, **_: Any) -> SearchResult:
            return SearchResult(site="leboncoin", query={}, total=2, scanned=2,
                                listings=_listings())

    monkeypatch.setattr(registry, "get", lambda _: Site())
    monkeypatch.setattr(server, "_cache", server.TTLCache(persist=True))

    # `call_tool` serializes the answer as the transport does.
    content = await server.mcp.call_tool("search", {"site": "leboncoin", "filters": filters})

    text = content[0].text if isinstance(content, list) else content[0][0].text
    text.encode()
    assert [a["title"] for a in json.loads(text)["listings"]] == ["Belle maison ", "Vue mer \U0001f30a"]


# Any text, halves often enough in it: `st.text()` alone never draws one.
_TEXT = st.lists(st.sampled_from(["\ud83d", "\udc00", "\U0001f30a", "é", "a"])
                 | st.characters()).map("".join)


@given(_TEXT)
@example("Belle maison \ud83d")
def test_every_text_of_an_ad_keeps_all_but_the_halves(text):
    kept = "".join(c for c in text if not "\ud800" <= c <= "\udfff")

    ad = Listing(site=text, id=text, url=text, title=text, description=text, category=text,
                 posted_at=text, images=[text], attributes={text: text},
                 price=Money(currency=text),
                 location=Location(city=text, zipcode=text, region=text, country=text),
                 seller=Seller(name=text, kind=text, url=text))

    assert ad.model_dump(exclude_none=True) == {
        "site": kept, "id": kept, "url": kept, "title": kept, "description": kept,
        "category": kept, "posted_at": kept, "images": [kept], "attributes": {kept: kept},
        "price": {"currency": kept},
        "location": {"city": kept, "zipcode": kept, "region": kept, "country": kept},
        "seller": {"name": kept, "kind": kept, "url": kept},
    }
