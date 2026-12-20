"""SeLoger adapter.

Architecture (discovered 2026-06):
    SeLoger migrated to a pure CSR (client-side rendering) micro-frontend
    architecture. However, the SERP page (/classified-search? URL) IS
    server-side rendered and fetchable via BRD Web Unlocker.

Primary path (BRD + SSR):
    BRD fetches https://www.seloger.com/classified-search?... and gets
    full SSR HTML (~1 MB) with div[id^="classified-card-"] elements.
    BeautifulSoup parses the DOM to extract listings.

    Location ID resolution: GET /search-mfe-bff/autocomplete?query={text}
    returns [{"id": "AD08FR37304", "label": "Annecy", ...}].
    Tried via plain httpx first (no auth needed in many cases).

Fallback path (Playwright browser):
    When BRD is unavailable or returns a GeeTest captcha, the browser
    backend navigates to /classified-search?, accepts cookies, waits for
    the SSR content to render, then extracts cards from the DOM.

Legacy path (JSON BFF interception):
    The old CSR architecture loaded listings via an internal AVIV BFF.
    This code is preserved — it may still work for detail pages or in
    future architecture revisions.

Search URL format (classified-search — SSR, programmatic):
    https://www.seloger.com/classified-search?distributionTypes=Buy
        &estateTypes=House,Apartment&locations=AD08FR37304&page=2

    Location IDs are resolved via:
    https://www.seloger.com/search-mfe-bff/autocomplete?query=Annecy

Legacy URL format (list.htm — now CSR only):
    https://www.seloger.com/list.htm?types=2&projects=2&places=[{cp:74000}]
        &price=NaN/300000&surface=40/NaN&rooms=2/NaN&nb=25&p=1

__NEXT_DATA__ layout (old SSR format, now unused):
    props.pageProps.cards.list[]        ← primary listing array
    props.pageProps.searchResults[]     ← fallback path seen on some pages

Card field mapping (JSON BFF format):
    id / hashID / estateId → Listing.id
    pricing.price          → Listing.price
    localisation.*         → Listing.location
    photos[].url           → Listing.images
    contact.*              → Listing.seller
    tags[]                 → Listing.attributes (rooms, surface, features)
    nature (int)           → Listing.category
    classifiedURL          → Listing.url
"""
from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Optional
from urllib.parse import urlencode

from ..backends import normalize_backend
from ..browser import get_pool, human_move, human_pause, human_scroll
from ..filters import SearchFilters, matches
from ..schemas import Listing, Location, Money, SearchResult, Seller
from .base import ScrapeAdapter, registry

log = logging.getLogger(__name__)

BASE = "https://www.seloger.com"
SERP_BASE = "https://www.seloger.com/classified-search"
AUTOCOMPLETE_API = "https://www.seloger.com/search-mfe-bff/autocomplete"

_NEXT_DATA_RE = re.compile(
    r'<script id="__NEXT_DATA__" type="application/json">(.+?)</script>',
    re.DOTALL,
)

# ---------- new SSR constants ----------

# classified-search URL param values
_DISTRIBUTION_TYPE: dict[str, str] = {
    "for_sale": "Buy",
    "for_rent": "Rent",
}
_ESTATE_TYPE: dict[str, str] = {
    "apartment": "Apartment",
    "house":     "House",
    "land":      "Land",
    "parking":   "Parking",
}

# Module-level in-memory cache: query string → SeLoger location ID
_LOCATION_CACHE: dict[str, str] = {}

# ---------- SERP card parse regexes ----------

# French numbers use   (narrow no-break space) as thousands separator
_NUM_SP = r'[\d \xa0 ]'  # digits + whitespace variants used in French prices

# Match a price (not price/m²): digits + spaces + € NOT followed by /m²
_PRICE_RE   = re.compile(r'(' + _NUM_SP + r'{3,})\s*€(?!\s*/)')
_PPM2_RE    = re.compile(r'(' + _NUM_SP + r'+)\s*€/m²')
_ROOMS_RE   = re.compile(r'(\d+)\s*pi[eè]ce', re.I)
_BEDS_RE    = re.compile(r'(\d+)\s*chambre', re.I)
_SURFACE_RE = re.compile(r'([\d,\.]+)\s*m[²2]', re.I)
# "District, City (74000)" or "City (74000)"
_CITY_ZIP_RE = re.compile(r'([^,\n]+),\s*([^(\n]+)\s*\((\d{5})\)')
# Lone DPE letter on its own line
_DPE_RE     = re.compile(r'(?:^|\n)\s*([A-G])\s*(?:\n|$)')
# Title attr: "Appartement à vendre - Annecy - 1 130 000 € - 3 pièces, 2 chambres, 103,8 m²"
_TITLE_PRICE_RE   = re.compile(r'(' + _NUM_SP + r'+)\s*€')
_TITLE_ROOMS_RE   = re.compile(r'(\d+)\s*pi[eè]ce', re.I)
_TITLE_BEDS_RE    = re.compile(r'(\d+)\s*chambre', re.I)
_TITLE_SURFACE_RE = re.compile(r'([\d,\.]+)\s*m[²2]', re.I)

# ---------- French département code → URL slug ----------

_DEPT_SLUG: dict[str, str] = {
    "01":"ain","02":"aisne","03":"allier","04":"alpes-de-haute-provence",
    "05":"hautes-alpes","06":"alpes-maritimes","07":"ardeche","08":"ardennes",
    "09":"ariege","10":"aube","11":"aude","12":"aveyron",
    "13":"bouches-du-rhone","14":"calvados","15":"cantal","16":"charente",
    "17":"charente-maritime","18":"cher","19":"correze",
    "2A":"corse-du-sud","2B":"haute-corse",
    "21":"cote-d-or","22":"cotes-d-armor","23":"creuse","24":"dordogne",
    "25":"doubs","26":"drome","27":"eure","28":"eure-et-loir","29":"finistere",
    "30":"gard","31":"haute-garonne","32":"gers","33":"gironde","34":"herault",
    "35":"ille-et-vilaine","36":"indre","37":"indre-et-loire","38":"isere",
    "39":"jura","40":"landes","41":"loir-et-cher","42":"loire",
    "43":"haute-loire","44":"loire-atlantique","45":"loiret","46":"lot",
    "47":"lot-et-garonne","48":"lozere","49":"maine-et-loire","50":"manche",
    "51":"marne","52":"haute-marne","53":"mayenne","54":"meurthe-et-moselle",
    "55":"meuse","56":"morbihan","57":"moselle","58":"nievre","59":"nord",
    "60":"oise","61":"orne","62":"pas-de-calais","63":"puy-de-dome",
    "64":"pyrenees-atlantiques","65":"hautes-pyrenees","66":"pyrenees-orientales",
    "67":"bas-rhin","68":"haut-rhin","69":"rhone","70":"haute-saone",
    "71":"saone-et-loire","72":"sarthe","73":"savoie","74":"haute-savoie",
    "75":"paris","76":"seine-maritime","77":"seine-et-marne","78":"yvelines",
    "79":"deux-sevres","80":"somme","81":"tarn","82":"tarn-et-garonne",
    "83":"var","84":"vaucluse","85":"vendee","86":"vienne","87":"haute-vienne",
    "88":"vosges","89":"yonne","90":"territoire-de-belfort","91":"essonne",
    "92":"hauts-de-seine","93":"seine-saint-denis","94":"val-de-marne",
    "95":"val-d-oise",
}

_TYPE_SLUG: dict[str, str] = {
    "apartment": "appartement",
    "house":     "maison",
    "land":      "terrain",
    "parking":   "parking",
}

_PROJECT_SLUG: dict[str, str] = {
    "for_sale": "achat",
    "for_rent": "location",
}

# SeLoger nature int → neutral property type label
_NATURE_LABEL: dict[int, str] = {
    1: "Appartement",
    2: "Maison",
    3: "Parking",
    4: "Terrain",
    5: "Programme neuf",
}


# ---------- helpers ----------

def _clean_number_str(s: str) -> Optional[str]:
    """Strip French whitespace (NBSP, narrow NBSP, regular) from number string, comma → dot."""
    cleaned = re.sub(r'[\s\xa0  ]', '', s).replace(',', '.')
    return cleaned if cleaned else None


def _slugify(text: str) -> str:
    """Lowercase + strip French accents + hyphenate for SeLoger URL paths."""
    import unicodedata
    nfkd = unicodedata.normalize("NFKD", text.lower())
    ascii_text = "".join(c for c in nfkd if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")


def _eur(amount: float) -> Optional[Money]:
    """A euro price, or None for an amount no ad can carry (negative, NaN, infinite)."""
    if not math.isfinite(amount) or amount < 0:
        return None
    return Money(amount=amount, currency="EUR")


# ---------- new SSR URL builder ----------

def _build_classified_search_url(location_id: str, filters: SearchFilters, page: int) -> str:
    """Build a /classified-search? URL (SSR-rendered, BRD-fetchable).

    Example:
        https://www.seloger.com/classified-search?distributionTypes=Buy
            &estateTypes=House,Apartment&locations=AD08FR37304
    """
    params: dict[str, Any] = {}
    params["distributionTypes"] = _DISTRIBUTION_TYPE.get(filters.kind or "", "Buy")
    if filters.property_type and filters.property_type in _ESTATE_TYPE:
        params["estateTypes"] = _ESTATE_TYPE[filters.property_type]
    else:
        params["estateTypes"] = "House,Apartment"
    params["locations"] = location_id
    if page > 1:
        params["page"] = page
    return f"{SERP_BASE}?{urlencode(params)}"


# ---------- legacy SEO URL builder (fallback when no location_id) ----------

def _build_url(query: Optional[str], filters: SearchFilters, page: int) -> str:
    """Build a SeLoger SEO search URL (CSR path — legacy fallback).

    Format: https://www.seloger.com/annonces/{project}/{type}/{location}/
    Filter params appended as query string.
    """
    project = _PROJECT_SLUG.get(filters.kind or "", "achat")
    type_slug = _TYPE_SLUG.get(filters.property_type or "", "appartement")

    if filters.city and filters.zipcode:
        loc = f"{_slugify(filters.city)}-{filters.zipcode}"
    elif filters.city:
        loc = _slugify(filters.city)
    elif filters.department:
        dept_code = filters.department.upper()
        dept_name = _DEPT_SLUG.get(dept_code, dept_code)
        loc = f"{dept_name}-{dept_code.lower()}"
    elif filters.zipcode:
        zc = filters.zipcode
        dept_code = zc[:2].upper()
        if dept_code in ("20",) and len(zc) >= 3:
            # Corse-du-Sud is 200xx-201xx, Haute-Corse 202xx and up (Bastia 20200).
            sub = zc[2]
            dept_code = "2A" if sub < "2" else "2B"
        dept_name = _DEPT_SLUG.get(dept_code, dept_code)
        loc = f"{dept_name}-{dept_code.lower()}"
    else:
        loc = ""
    # Zipcode and department are free text from the caller: one slug, so no
    # `/`, `?` or `#` of theirs can move the filters out of the query string.
    loc = _slugify(loc)

    parts = [BASE, "annonces", project]
    if type_slug:
        parts.append(type_slug)
    if loc:
        parts.append(loc)
    path = "/".join(parts) + "/"

    params: dict[str, Any] = {}
    if filters.price_min:
        params["prix_min"] = int(filters.price_min)
    if filters.price_max:
        params["prix_max"] = int(filters.price_max)
    if filters.surface_min:
        params["surface_min"] = int(filters.surface_min)
    if filters.surface_max:
        params["surface_max"] = int(filters.surface_max)
    if filters.rooms_min:
        params["nb_pieces_min"] = filters.rooms_min
    if filters.rooms_max:
        params["nb_pieces_max"] = filters.rooms_max
    if filters.bedrooms_min:
        params["nb_chambres_min"] = filters.bedrooms_min
    if query:
        params["keywords"] = query
    if page > 1:
        params["p"] = page

    qs = urlencode(params)
    return f"{path}?{qs}" if qs else path


# ---------- location ID resolution ----------

_AUTOCOMPLETE_PLACE_TYPES = [
    "HONU","NBH1","NBH3","AD09","NBH2","AD08","AD06","AD04","POCO","AD02"
]


async def _resolve_location_id(query: str) -> Optional[str]:
    """Resolve a city name or zipcode to a SeLoger location ID via autocomplete.

    Uses POST /search-mfe-bff/autocomplete with JSON body (discovered 2026-06).
    Returns None on any failure so callers can fall back gracefully.

    Response: [{"id": "AD08FR37304", "label": "Annecy (74000)", ...}]
    """
    import httpx
    body = {
        "text": query,
        "limit": 5,
        "placeTypes": _AUTOCOMPLETE_PLACE_TYPES,
        "parentTypes": _AUTOCOMPLETE_PLACE_TYPES,
        "locale": "fr",
    }
    try:
        async with httpx.AsyncClient(timeout=8, follow_redirects=True) as cx:
            r = await cx.post(
                AUTOCOMPLETE_API,
                json=body,
                headers={
                    "Referer": BASE + "/",
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Origin": BASE,
                },
            )
            log.debug("seloger: autocomplete %r → %s %dB", query, r.status_code, len(r.text))
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, list) and data:
                    first = data[0]
                    loc_id = (
                        first.get("id")
                        or first.get("placeId")
                        or first.get("locationId")
                    )
                    if loc_id:
                        return str(loc_id)
    except Exception as exc:
        log.debug("seloger: autocomplete failed for %r: %s", query, exc)
    return None


async def _resolve_location_id_via_browser(query: str) -> Optional[str]:
    """Resolve location ID using the browser context (has DataDome cookies).

    Calls the autocomplete API via page.evaluate() so the request inherits
    all browser cookies set during the DataDome warmup on homepage.
    """
    try:
        async with get_pool().page() as p:
            # Ensure we have a valid seloger.com context with cookies
            current = p.url or ""
            if "seloger.com" not in current:
                try:
                    await p.goto(BASE, wait_until="domcontentloaded", timeout=15000)
                    await human_pause(800, 1500)
                except Exception:
                    pass

            result = await p.evaluate(f"""async () => {{
                try {{
                    const body = {{
                        text: {query!r},
                        limit: 5,
                        placeTypes: ["HONU","NBH1","NBH3","AD09","NBH2","AD08","AD06","AD04","POCO","AD02"],
                        parentTypes: ["HONU","NBH1","NBH3","AD09","NBH2","AD08","AD06","AD04","POCO","AD02"],
                        locale: "fr"
                    }};
                    const r = await fetch('{AUTOCOMPLETE_API}', {{
                        method: 'POST',
                        headers: {{'Content-Type': 'application/json', 'Accept': 'application/json'}},
                        body: JSON.stringify(body)
                    }});
                    if (!r.ok) return null;
                    const data = await r.json();
                    if (!Array.isArray(data) || !data.length) return null;
                    const first = data[0];
                    return first.id || first.placeId || first.locationId || null;
                }} catch(e) {{ return null; }}
            }}""")
            if result:
                log.debug("seloger: browser autocomplete %r → %s", query, result)
                return str(result)
    except Exception as exc:
        log.debug("seloger: browser autocomplete failed for %r: %s", query, exc)
    return None


# ---------- new SSR card parser ----------

def _serp_card_to_listing(
    card_id: str,
    url: str,
    title_attr: str,
    text: str,
) -> Optional[Listing]:
    """Parse a SERP DOM card (SSR HTML) into a Listing.

    card_id   : value of div.id after stripping "classified-card-"
    url       : href from the covering-link anchor
    title_attr: title attribute — e.g.
        "Appartement à vendre - Annecy - 1 130 000 € - 3 pièces, 2 chambres, 103,8 m²"
    text      : div.innerText — multi-line with all visible fields
    """
    if not card_id:
        return None

    # Ensure absolute URL
    if url and not url.startswith("http"):
        url = BASE.rstrip("/") + "/" + url.lstrip("/")
    if not url:
        url = f"{BASE}/annonces/{card_id}.htm"

    # ---- price from innerText (most reliable) ----
    price: Optional[Money] = None
    pm = _PRICE_RE.search(text)
    if pm:
        raw = _clean_number_str(pm.group(1))
        if raw:
            try:
                price = _eur(float(raw))
            except (ValueError, TypeError):
                pass

    # Fall back: parse from title_attr
    if price is None:
        tm = _TITLE_PRICE_RE.search(title_attr)
        if tm:
            raw = _clean_number_str(tm.group(1))
            if raw:
                try:
                    price = _eur(float(raw))
                except (ValueError, TypeError):
                    pass

    # ---- attributes ----
    attrs: dict[str, str] = {}

    # Price per m²
    ppm2m = _PPM2_RE.search(text)
    if ppm2m:
        raw = _clean_number_str(ppm2m.group(1))
        if raw:
            attrs["Prix/m²"] = f"{raw} €/m²"

    # Rooms — prefer innerText, fall back to title
    rm = _ROOMS_RE.search(text) or _TITLE_ROOMS_RE.search(title_attr)
    if rm:
        attrs["Pièces"] = rm.group(1)

    # Bedrooms
    bm = _BEDS_RE.search(text) or _TITLE_BEDS_RE.search(title_attr)
    if bm:
        attrs["Chambres"] = bm.group(1)

    # Surface
    sm = _SURFACE_RE.search(text) or _TITLE_SURFACE_RE.search(title_attr)
    if sm:
        raw = _clean_number_str(sm.group(1))
        if raw:
            attrs["Surface"] = f"{raw} m²"

    # DPE class — lone letter on its own line in the innerText
    dpe_m = _DPE_RE.search(text)
    if dpe_m:
        attrs["Classe énergie"] = dpe_m.group(1)

    # ---- location from innerText ----
    location: Optional[Location] = None
    cz = _CITY_ZIP_RE.search(text)
    if cz:
        # group(1) = district/neighbourhood, group(2) = city, group(3) = zipcode
        city_part = cz.group(2).strip()
        zipcode = cz.group(3)
        location = Location(city=city_part, zipcode=zipcode)
    else:
        # Fall back: extract city name from title_attr second segment
        # "Type à vendre - City - price - ..."
        parts = title_attr.split(" - ")
        if len(parts) >= 2:
            location = Location(city=parts[1].strip())

    # ---- category from title_attr first segment ----
    category: Optional[str] = None
    if title_attr:
        first_seg = title_attr.split(" - ")[0].strip()
        if first_seg:
            category = first_seg

    # ---- title ----
    title = title_attr or card_id

    return Listing(
        site="seloger",
        id=card_id,
        url=url,
        title=title,
        price=price,
        category=category,
        location=location,
        attributes=attrs,
    )


# ---------- new SSR HTML parser ----------

def _parse_detail_html(html: str, url: str, source: str = "fetch") -> Optional[Listing]:
    """Parse a SeLoger detail page's HTML into a Listing, transport-agnostic.

    Shared by the Web Unlocker and residential-proxy detail paths. Tries,
    in order: UFRN (new CLDP), __NEXT_DATA__ (legacy SSR), inline JSON.
    Returns None if the page is a captcha/block or yields no listing data.
    The data is looked for first: a page that holds the listing may still name
    a captcha (an anti-bot script, a contact form), so the word only tells,
    in the log, why a page without data had none.
    """
    if not html or len(html) < 5000:
        log.debug("seloger detail: %s returned short/empty page for %s", source, url)
        return None

    # 1. New CLDP architecture: __UFRN_LIFECYCLE_SERVERREQUEST__
    listing = _parse_ufrn_detail(html, url)
    if listing:
        log.debug("seloger: %s detail parsed via UFRN for %s", source, url)
        return listing

    # 2. Legacy Next.js: __NEXT_DATA__
    nd = _extract_next_data(html)
    if nd:
        card = _find_detail_card(nd)
        if card:
            listing = listing_from_card(card)
            if listing:
                log.debug("seloger: %s detail parsed from __NEXT_DATA__ for %s", source, url)
                return listing

    # 3. window.__INITIAL_STATE__ / inline JSON blobs
    cards_raw, _ = _extract_from_rendered_html(html)
    if cards_raw:
        listing = listing_from_card(cards_raw[0])
        if listing:
            log.debug("seloger: %s detail parsed from inline JSON for %s", source, url)
            return listing

    if "geetest" in html.lower() or "captcha" in html.lower():
        log.debug("seloger detail: %s returned captcha page for %s", source, url)
    else:
        log.debug("seloger detail: %s returned no listing data for %s", source, url)
    return None


def _parse_serp_html(html: str) -> tuple[list[Listing], Optional[int]]:
    """Parse BRD-fetched /classified-search? SSR HTML into listings + total.

    Requires beautifulsoup4. Returns ([], None) gracefully if not installed
    or if no cards are found.
    """
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        log.warning("seloger: beautifulsoup4 not installed — pip install beautifulsoup4")
        return [], None

    soup = BeautifulSoup(html, "html.parser")

    # Total count from h1: "2 148 maisons et appartements à vendre – Annecy"
    total: Optional[int] = None
    h1 = soup.find("h1")
    if h1:
        h1_text = h1.get_text()
        m = re.search(
            r'([\d\s\xa0 ]+)\s*(maison|appartement|bien|annonce)',
            h1_text,
            re.I,
        )
        if m:
            raw = _clean_number_str(m.group(1))
            if raw:
                try:
                    total = int(float(raw)) or None
                except (ValueError, TypeError, OverflowError):  # 400 digits: float is inf
                    pass

    # Cards
    listings: list[Listing] = []
    for div in soup.find_all(id=re.compile(r'^classified-card-')):
        # bs4 types every attribute as `str | AttributeValueList`, but only
        # multi-valued ones (class, rel…) are lists: `id` is always a str.
        card_id = div["id"].replace("classified-card-", "")  # type: ignore[union-attr]
        # bs4's `find` overloads want `name` passed whenever `attrs` is; it
        # defaults to None at runtime, which is what this lookup means.
        link = div.find(attrs={"data-testid": "card-mfe-covering-link-testid"})  # type: ignore[call-overload]
        url = (link.get("href") or "") if link else ""
        title_attr = (link.get("title") or "") if link else ""
        text = div.get_text("\n")
        listing = _serp_card_to_listing(card_id, url, title_attr, text)
        if listing:
            listings.append(listing)

    log.debug("seloger: _parse_serp_html found %d cards, total=%s", len(listings), total)
    return listings, total


# ---------- DOM extraction via Playwright ----------

async def _extract_cards_from_dom(page) -> tuple[list[Listing], Optional[int]]:
    """Extract classified-card divs from a live Playwright page."""
    data = await page.evaluate("""() => {
        const cards = [];
        document.querySelectorAll('[id^="classified-card-"]').forEach(div => {
            const id = div.id.replace('classified-card-', '');
            const link = div.querySelector('[data-testid="card-mfe-covering-link-testid"]');
            cards.push({
                id,
                url: link ? (link.href || '') : '',
                title: link ? (link.getAttribute('title') || '') : '',
                text: div.innerText || ''
            });
        });
        const h1 = document.querySelector('h1');
        const h1Text = h1 ? h1.textContent : '';
        const m = h1Text.match(/([0-9 \\t\\n\\r\\u00a0]+)[^0-9]*(maison|appartement|bien|annonce)/i);
        const total = m ? parseInt(m[1].replace(/[^0-9]/g, '')) : null;
        return {cards, total};
    }""")
    listings: list[Listing] = []
    for card in (data.get("cards") or []):
        listing = _serp_card_to_listing(
            card["id"], card["url"], card["title"], card["text"]
        )
        if listing:
            listings.append(listing)
    return listings, data.get("total")


# ---------- JSON extraction (legacy BFF path) ----------

# What `json.loads` raises on a page it cannot decode: JSONDecodeError (a
# ValueError), ValueError past 4 300 digits in a number, RecursionError for
# arrays or objects nested too deep.
_JSON_ERRORS = (ValueError, RecursionError)


def _extract_next_data(html: str) -> Optional[dict]:
    m = _NEXT_DATA_RE.search(html)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except _JSON_ERRORS:
        return None


def _walk(obj: Any):
    """Every dict and list inside `obj`, `obj` included, depth first.

    Iterative: a payload nested deeper than the recursion limit must not raise.
    """
    stack = [obj]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            yield node
            stack.extend(reversed(list(node.values())))
        elif isinstance(node, list):
            yield node
            stack.extend(reversed(node))


# Known paths to the listings array inside __NEXT_DATA__
_LISTING_PATHS: list[tuple[str, ...]] = [
    ("props", "pageProps", "cards", "list"),
    ("props", "pageProps", "initialData", "cards", "list"),
    ("props", "pageProps", "searchResults", "listings"),
    ("props", "pageProps", "classifieds"),
    ("props", "pageProps", "ads"),
]

_TOTAL_PATHS: list[tuple[str, ...]] = [
    ("props", "pageProps", "cards", "pagination", "total"),
    ("props", "pageProps", "cards", "counts", "total"),
    ("props", "pageProps", "pagination", "total"),
    ("props", "pageProps", "totalCount"),
    ("props", "pageProps", "searchResults", "totalCount"),
]


def _get_by_path(data: dict, *keys: str) -> Any:
    node: Any = data
    for k in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(k)
    return node


_WINDOW_STATE_RE = re.compile(
    r'window\.__(?:INITIAL_(?:DATA|STATE)|STATE|REDUX_STATE|APP_STATE)__\s*=\s*(\{.+?\})\s*;',
    re.DOTALL,
)
_INLINE_JSON_RE = re.compile(
    r'<script[^>]*>\s*(\{"[a-z].*?"listings"\s*:.+?)\s*</script>',
    re.DOTALL | re.IGNORECASE,
)


def _extract_from_rendered_html(html: str) -> tuple[list[dict], Optional[int]]:
    """Fallback parser for BRD-rendered SeLoger pages (js_render=True)."""
    for m in _WINDOW_STATE_RE.finditer(html):
        try:
            data = json.loads(m.group(1))
            cards, total = parse_search_payload(data)
            if cards:
                return cards, total
        except _JSON_ERRORS:
            pass

    for m in _INLINE_JSON_RE.finditer(html):
        try:
            data = json.loads(m.group(1))
            cards, total = parse_search_payload(data)
            if cards:
                return cards, total
        except _JSON_ERRORS:
            pass

    for m in re.finditer(
        r'<script[^>]+type="application/json"[^>]*>(.+?)</script>', html, re.DOTALL
    ):
        try:
            data = json.loads(m.group(1))
            if isinstance(data, dict):
                cards, total = parse_search_payload(data)
                if cards:
                    return cards, total
        except _JSON_ERRORS:
            pass

    return [], None


def _walk_for_card_list(data: Any) -> list[dict]:
    """Fallback: find the largest list whose items look like SeLoger cards."""
    best: list[dict] = []
    for node in _walk(data):
        if not isinstance(node, list) or not node:
            continue
        first = node[0]
        if not isinstance(first, dict):
            continue
        has_id = "id" in first or "hashID" in first or "estateId" in first
        has_price = "pricing" in first or "classifiedURL" in first or "price" in first
        if has_id and has_price and len(node) > len(best):
            best = node
    return best


def _json_size(obj: Any) -> int:
    try:
        return len(json.dumps(obj))
    except Exception:
        return 0


def _find_total(data: Any) -> Optional[int]:
    for node in _walk(data):
        if isinstance(node, dict):
            for key in ("total", "totalCount", "nbResults", "count", "nbAnnonces"):
                t = node.get(key)
                if isinstance(t, int) and t > 0:
                    return t
    return None


def parse_search_payload(data: Optional[dict]) -> tuple[list[dict], Optional[int]]:
    if not isinstance(data, dict):
        return [], None

    cards: list[dict] = []
    for path in _LISTING_PATHS:
        result = _get_by_path(data, *path)
        if isinstance(result, list) and result and isinstance(result[0], dict):
            cards = result
            break

    if not cards:
        cards = _walk_for_card_list(data)

    total: Optional[int] = None
    for path in _TOTAL_PATHS:
        result = _get_by_path(data, *path)
        if isinstance(result, int) and result > 0:
            total = result
            break
    if total is None:
        for node in _walk(data):
            if isinstance(node, dict):
                t = node.get("total") or node.get("totalCount") or node.get("nbResults")
                if isinstance(t, int) and t > 0 and total is None:
                    total = t

    return cards, total


# ---------- listing parsing (legacy JSON BFF cards) ----------
# Pages are third-party input: a field whose value has another type than the one
# read there reads as absent, and the rest of the card is still read.

def _text(value: Any) -> Optional[str]:
    return value if isinstance(value, str) else None


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _coordinate(value: Any) -> Optional[float]:
    """A finite number, else None: text, a bool, NaN, an int past float range."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _amount(value: Any) -> Any:
    """A price as a card holds it, a number or its text; None for anything else (a bool too)."""
    if isinstance(value, str) or (isinstance(value, (int, float)) and not isinstance(value, bool)):
        return value
    return None


def _parse_price(card: dict) -> Optional[Money]:
    amount = _amount(_dict(card.get("pricing")).get("price"))
    if amount is None:
        amount = _amount(card.get("price"))
    if amount is None:
        return None
    try:
        return _eur(float(amount))
    except (ValueError, OverflowError):  # OverflowError: an int past float range
        return None


def _location_of(loc: Any) -> Optional[Location]:
    """The location an object holds; None for no object, or one where nothing is read."""
    if not isinstance(loc, dict):
        return None
    location = Location(
        city=_text(loc.get("city")) or _text(loc.get("cityLabel")),
        zipcode=_text(loc.get("postalCode")) or _text(loc.get("zipCode")),
        region=_text(loc.get("regionLabel")) or _text(loc.get("departmentLabel")),
        lat=_coordinate(loc.get("latitude")) or _coordinate(loc.get("lat")),
        lng=_coordinate(loc.get("longitude")) or _coordinate(loc.get("lng")),
    )
    return location if location != Location() else None


def _parse_location(card: dict) -> Optional[Location]:
    return _location_of(card.get("localisation")) or _location_of(card.get("location"))


def _parse_images(card: dict) -> list[str]:
    out: list[str] = []
    for p in _list(card.get("photos")):
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            url = _text(p.get("url")) or _text(p.get("src")) or _text(p.get("href"))
            if url is not None:
                out.append(url)
    return out


def _seller_of(contact: Any) -> Optional[Seller]:
    """The seller an object holds; None for no object, or one where nothing is read."""
    if not isinstance(contact, dict):
        return None
    profile = (_text(contact.get("profileType")) or _text(contact.get("type")) or "").lower()
    kind: Optional[str] = None
    if profile in ("agency", "developer", "pro", "professionnel"):
        kind = "pro"
    elif profile in ("private", "particulier"):
        kind = "private"
    name = _text(contact.get("agencyName")) or _text(contact.get("name"))
    seller = Seller(name=name, kind=kind)
    return seller if seller != Seller() else None


def _parse_seller(card: dict) -> Optional[Seller]:
    return _seller_of(card.get("contact")) or _seller_of(card.get("seller"))


_TAG_ROOMS_RE = re.compile(r"(\d+)\s*pi[eè]ce", re.I)
_TAG_BED_RE   = re.compile(r"(\d+)\s*chambre", re.I)
_TAG_SURF_RE  = re.compile(r"(\d+(?:[.,]\d+)?)\s*m[²2]", re.I)


def _parse_attributes(card: dict) -> dict[str, str]:
    attrs: dict[str, str] = {}

    if card.get("rooms") is not None:
        attrs["Pièces"] = str(card["rooms"])
    if card.get("bedrooms") is not None:
        attrs["Chambres"] = str(card["bedrooms"])
    if card.get("surface") is not None:
        attrs["Surface"] = f"{card['surface']} m²"

    pricing = card.get("pricing") or {}
    if isinstance(pricing, dict) and pricing.get("pricePerMeter"):
        attrs["Prix/m²"] = f"{pricing['pricePerMeter']} €/m²"

    energy = card.get("energy") or card.get("energyRate") or card.get("dpe")
    if energy:
        attrs["Classe énergie"] = str(energy).upper()[:1] if str(energy).upper()[:1] in "ABCDEFG" else str(energy)
    ges = card.get("ges") or card.get("gesRate")
    if ges:
        attrs["GES"] = str(ges).upper()[:1] if str(ges).upper()[:1] in "ABCDEFG" else str(ges)

    for tag in _list(card.get("tags")):
        if not isinstance(tag, str):
            continue
        tl = tag.lower()
        if "terrasse" in tl:
            attrs["terrasse"] = "oui"
        elif "balcon" in tl:
            attrs["balcon"] = "oui"
        elif "jardin" in tl:
            attrs["jardin"] = "oui"
        elif "ascenseur" in tl:
            attrs["ascenseur"] = "oui"
        elif "cave" in tl:
            attrs["cave"] = "oui"
        elif "piscine" in tl:
            attrs["piscine"] = "oui"
        elif "parking" in tl or "garage" in tl:
            attrs.setdefault("parking", tag)
        m = _TAG_ROOMS_RE.search(tag)
        if m:
            attrs.setdefault("Pièces", m.group(1))
        m = _TAG_BED_RE.search(tag)
        if m:
            attrs.setdefault("Chambres", m.group(1))
        m = _TAG_SURF_RE.search(tag)
        if m:
            attrs.setdefault("Surface", f"{m.group(1)} m²")

    return attrs


def _parse_category(card: dict) -> Optional[str]:
    nature = card.get("nature")
    if isinstance(nature, int) and not isinstance(nature, bool):  # True is no nature code
        return _NATURE_LABEL.get(nature)
    if isinstance(nature, str) and nature:
        return nature
    ctype = _text(card.get("type")) or _text(card.get("cardType"))
    if ctype is not None and ctype not in ("classified", "card"):
        return ctype
    return None


def _parse_url(card: dict) -> str:
    url = _text(card.get("classifiedURL")) or _text(card.get("url"))
    if url:
        return url
    cid = card.get("id") or card.get("hashID") or card.get("estateId")
    return f"{BASE}/annonces/{cid}.htm" if cid else BASE


def listing_from_card(card: dict) -> Optional[Listing]:
    if not isinstance(card, dict):
        return None
    cid = card.get("id") or card.get("hashID") or card.get("estateId")
    if cid is None:
        return None
    return Listing(
        site="seloger",
        id=str(cid),
        url=_parse_url(card),
        title=_text(card.get("title")) or "",
        price=_parse_price(card),
        description=_text(card.get("description")),
        category=_parse_category(card),
        images=_parse_images(card),
        location=_parse_location(card),
        seller=_parse_seller(card),
        posted_at=_text(card.get("publicationDate")) or _text(card.get("creationDate")),
        attributes=_parse_attributes(card),
    )


# ---------- detail page (legacy) ----------

_DETAIL_PATHS: list[tuple[str, ...]] = [
    ("props", "pageProps", "classified"),
    ("props", "pageProps", "ad"),
    ("props", "pageProps", "listing"),
    ("props", "pageProps", "annonce"),
]


def _find_detail_card(data: dict) -> Optional[dict]:
    for path in _DETAIL_PATHS:
        node = _get_by_path(data, *path)
        if isinstance(node, dict) and ("id" in node or "hashID" in node):
            return node
    best: Optional[dict] = None
    for node in _walk(data):
        if isinstance(node, dict) and ("id" in node or "hashID" in node):
            if "classifiedURL" in node or "pricing" in node:
                if best is None or len(node) > len(best):
                    best = node
    return best


# ---------- UFRN detail page parser (new architecture, 2026+) ----------

_UFRN_RE = re.compile(
    r'window\["__UFRN_LIFECYCLE_SERVERREQUEST__"\]=JSON\.parse\("(.+?)"\);</script>',
    re.DOTALL,
)

_CLEAN_PRICE_RE = re.compile(r'(\d[\d\s\xa0 ]*)\s*€')


def _parse_ufrn_detail(html: str, url: str) -> Optional[Listing]:
    """Parse SeLoger detail page using the __UFRN_LIFECYCLE_SERVERREQUEST__ blob.

    SeLoger's new CLDP architecture (2026+) embeds listing data as a
    double-JSON-encoded window variable instead of __NEXT_DATA__.

    Returns None if the blob is absent or yields insufficient data, a blob
    that is not an object holding `app_cldp.data.classified` included. A
    section or an element of another type than the one read there is
    skipped, and the rest of the classified is still read.
    """
    m = _UFRN_RE.search(html)
    if not m:
        return None
    try:
        data = json.loads(json.loads('"' + m.group(1) + '"'))
    except _JSON_ERRORS:
        return None

    classified = _dict(_get_by_path(data, "app_cldp", "data", "classified"))
    if not classified:
        return None

    sections = _dict(classified.get("sections"))
    meta = _dict(classified.get("metadata"))

    # ---- ID / URL ----
    cid = classified.get("id") or meta.get("legacyId") or ""
    if not cid:
        return None
    listing_id = str(meta.get("legacyId") or cid)

    # ---- price ----
    price: Optional[Money] = None
    aria = _text(_get_by_path(
        sections, "price", "base", "main", "value", "main", "ariaLabel")) or ""
    pm = re.search(r"(\d+)", aria.replace(" ", "").replace("\xa0", "").replace(" ", ""))
    if pm:
        price = _eur(float(pm.group(1)))  # 400 digits read as inf, which _eur refuses

    # ---- description ----
    desc_section = _dict(sections.get("description"))
    description: Optional[str] = _text(desc_section.get("description")) or None
    headline: str = _text(desc_section.get("headline")) or ""

    # ---- location ----
    addr = _dict(_get_by_path(sections, "location", "address"))
    location: Optional[Location] = Location(
        city=_text(addr.get("city")),
        zipcode=_text(addr.get("zipCode")),
    )
    if location == Location():
        location = None  # nothing read: as if absent

    # ---- attributes from hardFacts ----
    attrs: dict[str, str] = {}
    for fact in _list(_get_by_path(sections, "hardFacts", "facts")):
        if not isinstance(fact, dict):
            continue
        ftype = fact.get("type", "")
        val = fact.get("splitValue") or fact.get("value") or ""
        if ftype == "numberOfRooms":
            attrs["Pièces"] = str(val)
        elif ftype == "numberOfBedrooms":
            attrs["Chambres"] = str(val)
        elif ftype == "livingSpace":
            attrs["Surface"] = f"{val} m²" if not str(val).endswith("m²") else str(val)
        elif ftype == "plotSpace":
            attrs["Terrain"] = str(fact.get("value") or val)  # a null value is no value

    # ---- features (preview + details) ----
    _FEAT_MAP = {
        "piscine": "piscine", "pool": "piscine", "swimming": "piscine",
        "terrasse": "terrasse", "balcon": "balcon",
        "jardin": "jardin", "cave": "cave",
        "garage": "parking", "parking": "parking", "box de": "parking",
        "ascenseur": "ascenseur", "digicode": "digicode",
        "gardien": "gardien",
    }
    feat_section = _dict(sections.get("features"))
    preview_list = _list(feat_section.get("preview"))
    details_raw = feat_section.get("details") or {}
    # details is a dict with 'categories' → list of {title, elements:[{icon,value}]}
    details_list: list[dict] = []
    if isinstance(details_raw, dict):
        for cat in _list(details_raw.get("categories")):
            for el in _list(_dict(cat).get("elements")):
                if isinstance(el, dict):
                    details_list.append(el)
    elif isinstance(details_raw, list):
        for item in details_raw:
            if isinstance(item, dict) and "items" in item:
                details_list.extend(_list(item["items"]))
            elif isinstance(item, dict):
                details_list.append(item)
    all_features: list = preview_list + details_list
    for feat in all_features:
        if not isinstance(feat, dict):
            continue
        val_str = (str(feat.get("value") or "") + " " + str(feat.get("icon") or "")).lower()
        for kw, attr_key in _FEAT_MAP.items():
            if kw in val_str:
                attrs.setdefault(attr_key, "oui")

    # Also scan description text for key amenities not listed as features
    desc_lower = (description or "").lower()
    for kw, attr_key in _FEAT_MAP.items():
        if kw in desc_lower:
            attrs.setdefault(attr_key, "oui (desc)")

    # ---- energy / DPE ----
    for cert in _list(_get_by_path(sections, "energy", "certificates")):
        for feat in _list(_dict(cert).get("features")):
            if not isinstance(feat, dict):
                continue
            ftype = feat.get("type", "")
            val = _text(feat.get("value"))
            if ftype == "energyClassification" and val and val[0] in "ABCDEFG":
                attrs.setdefault("Classe énergie", val[0])
            elif ftype == "greenhouseGasClassification" and val and val[0] in "ABCDEFG":
                attrs.setdefault("GES", val[0])

    # ---- images ----
    images: list[str] = []
    for item in _list(_get_by_path(sections, "gallery", "images")):
        img = _dict(item)
        src = _text(img.get("url")) or _text(img.get("src"))
        if src:
            images.append(src)

    # ---- title ----
    title = headline or f"SeLoger #{listing_id}"

    log.debug("seloger: UFRN parsed detail id=%s price=%s desc=%s chars attrs=%s",
              listing_id, price, len(description or ""), list(attrs.keys()))

    return Listing(
        site="seloger",
        id=listing_id,
        url=url,
        title=title,
        price=price,
        description=description,
        category=_text(_get_by_path(classified, "rawData", "propertyTypeLabel")),
        images=images,
        location=location,
        attributes=attrs,
    )


# ---------- GDPR consent ----------

async def _accept_cookies(page) -> None:
    """Accept the Usercentrics GDPR consent banner on SeLoger.

    Waits up to 4 s for UC_UI to initialise, then accepts programmatically.
    Falls back to clicking the visible "Tout accepter" button.
    Safe to call multiple times — no-ops once already accepted.
    """
    accepted = await page.evaluate("""async () => {
        for (let i = 0; i < 20; i++) {
            if (window.UC_UI && typeof window.UC_UI.acceptAllConsents === 'function') {
                try { window.UC_UI.acceptAllConsents(); return true; } catch(e) {}
            }
            await new Promise(r => setTimeout(r, 200));
        }
        return false;
    }""")
    if accepted:
        log.debug("seloger: consent accepted via UC_UI.acceptAllConsents()")
        return

    for sel in [
        "[data-testid='uc-accept-all-button']",
        "#uc-accept-all-button",
        "button:has-text('Tout accepter')",
        "button:has-text('Accepter tout')",
        "button:has-text('Accepter')",
    ]:
        try:
            btn = page.locator(sel).first
            if await btn.is_visible(timeout=1500):
                await btn.click()
                log.debug("seloger: consent button clicked (%s)", sel)
                return
        except Exception:
            pass


# ---------- adapter ----------

class SelogerAdapter(ScrapeAdapter):
    id = "seloger"
    description = (
        "SeLoger.fr — French real-estate classifieds (achat & location). "
        "Search (SERP): Playwright browser recommended (BRD gets GeeTest captcha intermittently). "
        "Detail pages: BRD works reliably (DataDome bypassed) — returns full description, "
        "price, surface, rooms, DPE, photos, and amenities (piscine, terrasse, etc.) "
        "via the __UFRN_LIFECYCLE_SERVERREQUEST__ SSR blob."
    )
    domains = ("seloger.com",)

    async def search(
        self,
        query: Optional[str] = None,
        filters: Optional[dict] = None,
        page: int = 1,
        limit: int = 20,
        backend: str = "auto",
    ) -> SearchResult:
        sf = SearchFilters(**(filters or {}))
        if sf.near and not sf.city and not sf.zipcode and not sf.department:
            from ..geo import reverse_geocode
            addr = await reverse_geocode(sf.near.lat, sf.near.lng)
            if addr:
                sf = sf.model_copy(update={
                    "city": addr.get("city"),
                    "zipcode": addr.get("postcode") or sf.zipcode,
                })
        if sf.zipcode and not sf.city:
            from ..geo import geocode as _geocode, reverse_geocode as _rev
            pt = await _geocode(sf.zipcode, country="fr")
            if pt:
                addr = await _rev(pt.lat, pt.lng)
                if addr and addr.get("city"):
                    sf = sf.model_copy(update={"city": addr["city"]})

        # Resolve SeLoger location ID for the /classified-search? URL
        location_id = await self._get_location_id(sf)

        return await self._search_with(
            query=query,
            filters=sf,
            start_page=page,
            limit=limit,
            backend=backend,
            location_id=location_id,
        )

    async def _get_location_id(self, filters: SearchFilters) -> Optional[str]:
        """Resolve filters → SeLoger location ID, with module-level cache.

        Resolution order:
        1. Module-level cache (instant)
        2. Plain httpx to autocomplete API (fast, no browser needed)
        3. Browser-context fetch (uses DataDome cookies, slower first call)
        """
        query = (
            filters.zipcode
            or filters.city
            or (f"dept {filters.department}" if filters.department else None)
        )
        if not query:
            return None
        if query in _LOCATION_CACHE:
            return _LOCATION_CACHE[query]

        # Try plain httpx first
        loc_id = await _resolve_location_id(query)

        # Fall back to browser-context fetch (has DataDome cookies)
        if not loc_id:
            loc_id = await _resolve_location_id_via_browser(query)

        if loc_id:
            _LOCATION_CACHE[query] = loc_id
            log.debug("seloger: location_id for %r → %s", query, loc_id)
        return loc_id

    async def _search_with(
        self,
        query: Optional[str],
        filters: SearchFilters,
        start_page: int,
        limit: int,
        backend: str = "auto",
        max_pages: int = 5,
        location_id: Optional[str] = None,
    ) -> SearchResult:
        kept: list[Listing] = []
        others: list[Listing] = []   # read and paid for, not returned: for the store
        seen_ids: set[str] = set()
        total: Optional[int] = None
        page = start_page

        while len(kept) < limit and page < start_page + max_pages:
            if location_id:
                # Primary path: SSR /classified-search? URL
                url = _build_classified_search_url(location_id, filters, page)
                listings_page, page_total = await self._fetch_serp_page(url, backend)
            else:
                # Legacy fallback: CSR SEO URL via browser
                url = _build_url(query, filters, page)
                raw_cards, page_total = await self._fetch_page_browser_json(url)
                listings_page = [l for l in (listing_from_card(c) for c in raw_cards) if l]

            if page_total is not None:
                total = page_total
            if not listings_page:
                break

            for listing in listings_page:
                if listing.id in seen_ids:
                    continue
                seen_ids.add(listing.id)
                if len(kept) < limit and matches(listing, filters):
                    kept.append(listing)
                else:
                    others.append(listing)

            page += 1

        return SearchResult(
            site=self.id,
            query={"text": query, "filters": filters.model_dump(exclude_none=True), "page": start_page},
            total=total,
            page=start_page,
            listings=kept,
            also_read=others,
        )

    @staticmethod
    def _normalize_backend(backend: str | None) -> str:
        """Normalize + reject backends seloger doesn't serve.

        Seloger uses only the residential proxy and the local browser. The
        Web Unlocker path is retired here (residential is faster + cheaper and
        clears GeeTest in practice), so a forced 'unlocker' fails loudly
        instead of silently taking a path we no longer maintain.
        """
        be = normalize_backend(backend)
        if be == "unlocker":
            raise ValueError(
                "backend='unlocker' is not used for seloger — it uses the "
                "residential proxy and the local browser only. Use 'proxy', "
                "'browser', or 'auto'."
            )
        return be

    async def _fetch_serp_page(
        self, url: str, backend: str = "auto"
    ) -> tuple[list[Listing], Optional[int]]:
        """Fetch a /classified-search? page and return Listing objects + total.

        Tries the residential proxy (SSR HTML parse) first, then falls back to
        Playwright DOM extraction if the proxy fails or returns a captcha.
        """
        backend = self._normalize_backend(backend)
        proxy_ready = self._proxy_ready()

        if backend == "browser":
            return await self._fetch_serp_browser(url)

        if backend == "proxy":
            if not proxy_ready:
                raise ValueError(
                    "backend='proxy' requires BRD_CUSTOMER + BRD_RESIDENTIAL_ZONE + "
                    "BRD_RESIDENTIAL_PASSWORD in .env"
                )
            return await self._fetch_serp_proxy(url)

        # auto: prefer residential proxy (fast + cheap, clears GeeTest), fall
        # back to the local browser on block/parse failure.
        if proxy_ready:
            try:
                listings, total = await self._fetch_serp_proxy(url)
                if listings:
                    return listings, total
            except Exception as e:
                log.warning("seloger: proxy SERP fetch failed (%s), trying browser", e)

        return await self._fetch_serp_browser(url)

    # Navigation headers only — same rationale as leboncoin: `ProxyClient`
    # impersonates a real Chrome, so User-Agent and Sec-Ch-Ua come from the
    # profile that also produced the TLS handshake instead of being pinned here.
    _BROWSER_HEADERS = {
        "Accept": (
            "text/html,application/xhtml+xml,application/xml;q=0.9,"
            "image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    }

    @staticmethod
    def _proxy_ready() -> bool:
        from .. import brd_secrets
        return brd_secrets.proxy_ready("residential")

    async def _fetch_serp_proxy(self, url: str) -> tuple[list[Listing], Optional[int]]:
        """Fetch /classified-search? SSR HTML via BD residential proxy + Chrome headers.

        Mirrors leboncoin's residential path. SeLoger SERP is GeeTest-protected,
        so this may still hit a captcha page even on a clean residential IP — in
        that case it raises so `auto` can fall back to the browser.
        """
        from ..proxy_client import ProxyClient, ProxyConfig
        cfg = ProxyConfig.from_env("residential")
        async with ProxyClient(cfg, timeout=30.0) as cli:
            r = await cli.get(url, headers=self._BROWSER_HEADERS)
        if r.status_code != 200:
            raise ValueError(f"seloger proxy SERP http={r.status_code}")
        html = r.text
        listings, total = _parse_serp_html(html)
        if listings:
            return listings, total
        if "geetest" in html.lower() or "captcha" in html.lower():
            raise ValueError("seloger: proxy returned captcha/GeeTest page")
        return listings, total

    async def _get_detail_proxy(self, url: str) -> Listing:
        """Fetch a SeLoger detail page via BD residential proxy + Chrome headers."""
        from ..proxy_client import ProxyClient, ProxyConfig
        cfg = ProxyConfig.from_env("residential")
        async with ProxyClient(cfg, timeout=30.0) as cli:
            r = await cli.get(url, headers=self._BROWSER_HEADERS)
        if r.status_code != 200:
            raise ValueError(f"seloger proxy detail http={r.status_code}")
        listing = _parse_detail_html(r.text, url, source="proxy")
        if listing:
            return listing
        raise ValueError(
            f"seloger detail: no listing data via proxy for {url} (try backend='browser')"
        )

    async def _fetch_serp_browser(self, url: str) -> tuple[list[Listing], Optional[int]]:
        """Load a /classified-search? page in Playwright and extract cards from DOM."""
        async with get_pool().page() as p:
            # Warm up on homepage to solve DataDome / consent
            try:
                await p.goto(BASE, wait_until="domcontentloaded", timeout=20000)
                await human_pause(1200, 2000)
                await _accept_cookies(p)
                await human_pause(600, 1200)
            except Exception:
                pass

            try:
                await p.goto(url, wait_until="commit", timeout=45000)
            except Exception:
                pass
            await human_pause(1500, 3000)
            await _accept_cookies(p)
            await human_pause(800, 1500)
            try:
                await human_move(p)
                await human_scroll(p, steps=4)
            except Exception:
                pass
            try:
                await p.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            await human_pause(600, 1200)

            return await _extract_cards_from_dom(p)

    async def _fetch_page_browser_json(self, url: str) -> tuple[list[dict], Optional[int]]:
        """Load SeLoger in Playwright and intercept BFF JSON responses.

        SeLoger is pure CSR on non-SERP URLs: the HTML shell is empty.
        The JS calls the AVIV BFF; we capture every JSON response ≥ 1 KB
        and walk them for listing data.
        """
        captured: list[dict] = []

        async def _on_response(resp) -> None:
            try:
                ct = resp.headers.get("content-type", "")
                if "json" not in ct or resp.status != 200:
                    return
                body = await resp.json()
                if isinstance(body, (dict, list)):
                    captured.append({"_url": resp.url, "_body": body})
                    log.debug("seloger captured %s (%d keys)",
                              resp.url[:120],
                              len(body) if isinstance(body, dict) else len(body))
            except Exception:
                pass

        async with get_pool().page() as p:
            p.on("response", _on_response)

            try:
                await p.goto(BASE, wait_until="domcontentloaded", timeout=20000)
                await human_pause(1500, 2500)
                await _accept_cookies(p)
                await human_pause(800, 1500)
            except Exception:
                pass

            try:
                await p.goto(url, wait_until="commit", timeout=45000)
            except Exception:
                pass
            await human_pause(1500, 3000)
            await _accept_cookies(p)
            await human_pause(1000, 2000)
            try:
                await human_move(p)
                await human_scroll(p, steps=4)
            except Exception:
                pass
            try:
                await p.wait_for_load_state("networkidle", timeout=20000)
            except Exception:
                pass
            await human_pause(800, 1500)

        candidates = sorted(captured, key=lambda x: _json_size(x["_body"]), reverse=True)
        for item in candidates:
            body = item["_body"]
            cards, total = parse_search_payload(body if isinstance(body, dict) else {})
            if cards:
                return cards, total
            cards = _walk_for_card_list(body)
            if cards:
                total = _find_total(body)
                return cards, total

        return [], None

    async def get_detail(self, url: str, backend: str = "auto") -> Listing:
        backend = self._normalize_backend(backend)
        proxy_ready = self._proxy_ready()

        if backend == "proxy":
            if not proxy_ready:
                raise ValueError(
                    "backend='proxy' requires BRD_CUSTOMER + BRD_RESIDENTIAL_ZONE + "
                    "BRD_RESIDENTIAL_PASSWORD in .env"
                )
            return await self._get_detail_proxy(url)

        if backend == "browser":
            return await self._get_detail_browser(url)

        # auto: residential proxy first, browser fallback.
        primary, secondary = ("proxy", "browser") if proxy_ready else ("browser", "browser")
        try:
            return await self._dispatch_detail(primary, url)
        except Exception as primary_err:
            if secondary == primary:
                raise primary_err
        return await self._dispatch_detail(secondary, url)

    async def _dispatch_detail(self, backend: str, url: str) -> Listing:
        if backend == "proxy":
            return await self._get_detail_proxy(url)
        return await self._get_detail_browser(url)

    async def _get_detail_browser(self, url: str) -> Listing:
        """Load a SeLoger detail page; intercept BFF JSON to get the classified."""
        captured: list[dict] = []

        async def _on_response(resp) -> None:
            try:
                ct = resp.headers.get("content-type", "")
                if "json" not in ct or resp.status != 200:
                    return
                body = await resp.json()
                if isinstance(body, (dict, list)):
                    captured.append({"_url": resp.url, "_body": body})
            except Exception:
                pass

        async with get_pool().page() as p:
            p.on("response", _on_response)
            try:
                await p.goto(url, wait_until="commit", timeout=45000)
            except Exception:
                pass
            await human_pause(1200, 2800)
            try:
                await human_move(p)
                await human_scroll(p, steps=2)
            except Exception:
                pass
            try:
                await p.wait_for_load_state("networkidle", timeout=15000)
            except Exception:
                pass
            await human_pause(400, 800)

        candidates = sorted(captured, key=lambda x: _json_size(x["_body"]), reverse=True)
        for item in candidates:
            body = item["_body"]
            card = _find_detail_card(body if isinstance(body, dict) else {})
            if card:
                listing = listing_from_card(card)
                if listing:
                    return listing
            cards = _walk_for_card_list(body)
            if cards:
                listing = listing_from_card(cards[0])
                if listing:
                    return listing

        raise ValueError(
            f"no listing data captured for {url} — DataDome may have challenged the browser"
        )


registry.register(SelogerAdapter())
