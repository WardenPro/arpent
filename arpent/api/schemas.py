"""Response models of `/api/v1/*` — the OpenAPI contract the TS client is built from.

Kept separate from the domain dicts (`tools.cache_search.card`) on purpose:
the domain may grow fields, the contract only changes when this file does,
and the contract test diffs the generated schema.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class MarketPosition(BaseModel):
    """Where the asking price sits against its local market (None = not scored)."""

    model_config = ConfigDict(extra="allow")

    score: Optional[float] = None
    decote_pct: Optional[float] = None
    robust_z: Optional[float] = None
    confidence: Optional[str] = None
    penalties: Optional[Any] = None
    market: Optional[dict[str, Any]] = None


class Proximity(BaseModel):
    """Straight-line distances (metres) from the ad's point — blurred by
    leboncoin by a few hundred metres — to the nearest train station and
    school of each level; None beyond 25 km."""

    station_m: Optional[int] = None
    station_name: Optional[str] = None
    ecole_m: Optional[int] = Field(None, description="Maternelle ou élémentaire, la plus proche")
    maternelle_m: Optional[int] = None
    elementaire_m: Optional[int] = None
    college_m: Optional[int] = None
    lycee_m: Optional[int] = None


class ListingCard(BaseModel):
    id: str
    site: str
    kind: Optional[str] = None
    title: Optional[str] = None
    url: Optional[str] = None
    price: Optional[float] = None
    price_per_sqm: Optional[float] = None
    price_warning: Optional[str] = None
    surface: Optional[float] = None
    rooms: Optional[int] = None
    bedrooms: Optional[int] = None
    property_type: Optional[str] = None
    # true: meublé, false: non meublé, null: the ad does not say.
    furnished: Optional[bool] = None
    dpe: Optional[str] = None
    ges: Optional[str] = None
    seller_kind: Optional[str] = None
    city: Optional[str] = None
    zipcode: Optional[str] = None
    insee_code: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    year: Optional[int] = None
    mileage_km: Optional[int] = None
    fuel: Optional[str] = None
    gearbox: Optional[str] = None
    first_seen_at: Optional[int] = None
    last_seen_at: Optional[int] = None
    images: list[str]
    excerpt: str
    is_new: bool
    market: Optional[MarketPosition] = None
    proximity: Optional[Proximity] = None
    # Set once the ad has left the site (a favourite keeps it; a search never finds it).
    removed_at: Optional[int] = None


class SearchPage(BaseModel):
    total: int
    median_price: Optional[float] = None
    median_ppsqm: Optional[float] = None
    unread_sales: int = Field(
        0, description="Ventes du résultat pas encore analysées : elles ne sont dans aucune médiane")
    page: int
    page_size: int
    ranked_within: Optional[int] = None
    listings: list[ListingCard]


class ListingFull(ListingCard):
    description: Optional[str] = None
    # Stored with every ad, shown on the detail page only.
    department: Optional[str] = None
    region: Optional[str] = None
    vehicle_type: Optional[str] = None
    # When the site says the ad was published, and how long it has been (or
    # was, once removed) on the market, in days.
    posted_at: Optional[int] = None
    days_online: Optional[float] = None


class TrendYear(BaseModel):
    year: int
    n: int = Field(description="Ventes de l'année dans le périmètre")
    median: Optional[float] = Field(
        None, description="Médiane de l'année, absente sous `min_sales` ventes")


class PriceTrend(BaseModel):
    """« Tendance du quartier » : la médiane annuelle des ventes DVF comparables."""

    basis: Literal["built", "land", "unit"]
    unit: str = Field(description="€/m², €/m² de terrain, ou € pour un parking")
    scope: Optional[str] = Field(None, description="Pour un terrain : à bâtir, ou tous usages")
    property_type: Optional[str] = None
    radius_m: int = Field(description="Rayon du disque de ventes autour de l'annonce")
    min_sales: int = Field(description="Ventes qu'une année doit compter pour avoir une médiane")
    surface_band: Optional[list[float]] = Field(
        None, description="Bornes de surface des ventes retenues, en m²")
    years: list[TrendYear]
    from_year: int
    to_year: int
    change_pct: float = Field(description="Évolution de la médiane de `from_year` à `to_year`")
    listing_value: Optional[float] = Field(
        None, description="La valeur de l'annonce sur la même base")


class PriceLevel(BaseModel):
    """One asking price of an ad, and how long we saw it stand."""

    observed_at: int = Field(description="Première observation de ce prix (secondes Unix)")
    price: float
    last_observed_at: Optional[int] = Field(
        None, description="Dernière observation de ce prix (secondes Unix)")


class RentSide(BaseModel):
    """The comparable rentals announced as furnished, or as unfurnished."""

    n: int
    median: Optional[float] = Field(
        None, description="Loyer mensuel médian, absent sous 3 annonces")


class RentSides(BaseModel):
    """Both sides of a `RentSummary`. An ad that does not say is in neither."""

    furnished: RentSide
    unfurnished: RentSide


class RentSummary(BaseModel):
    """The monthly rents asked for comparable rentals, at one scale: all of
    them together, then each side apart in `by_furnishing`."""

    scope: Literal["nearby", "commune", "department"]
    name: Optional[str] = Field(None, description="La commune, ou le code du département")
    radius_m: Optional[int] = Field(None, description="Pour `nearby` : le rayon retenu")
    n: int = Field(description="Locations comparables, retirées depuis moins d'un an comprises")
    median: Optional[float] = Field(
        None, description="Loyer mensuel médian, absent sous 3 annonces")
    p25: Optional[float] = None
    p75: Optional[float] = None
    by_furnishing: RentSides = Field(
        description="Les mêmes locations, meublées et non meublées à part ; "
                    "une annonce qui ne le dit pas n'est dans aucune des deux")


class NearbyRental(BaseModel):
    id: str
    price: float = Field(description="Loyer mensuel demandé")
    surface: Optional[float] = None
    rooms: Optional[int] = None
    city: Optional[str] = None
    furnished: Optional[bool] = Field(
        None, description="true meublé, false non meublé, null : l'annonce ne le dit pas")
    removed_at: Optional[int] = None
    dist_m: float


class RentReference(BaseModel):
    """« Carte des loyers » (ANIL) : le loyer estimé de ce logement, charges
    comprises. C'est un loyer non meublé, sauf pour une annonce meublée : il est
    alors augmenté de la prime du meublé et n'a pas d'intervalle."""

    commune: str
    year: int
    rent: float
    low: Optional[float] = Field(None, description="Absent pour une estimation meublée")
    high: Optional[float] = Field(None, description="Absent pour une estimation meublée")
    furnished: bool = Field(
        description="true : estimation meublée ; false : non meublée, y compris quand "
                    "l'annonce ne dit pas son état")
    premium_pct: Optional[float] = Field(
        None, description="Prime du meublé comprise dans `rent`, en % ; absente si non meublé")


class RentMarket(BaseModel):
    """« Loyers aux alentours » d'une location, en euros par mois."""

    furnished: Optional[bool] = Field(
        None, description="État de l'annonce affichée : true meublé, false non meublé, "
                          "null si elle ne le dit pas")
    surface_band: Optional[list[float]] = Field(
        None, description="Bornes de surface des locations retenues, en m²")
    summaries: list[RentSummary] = []
    nearby: list[NearbyRental] = []
    reference: Optional[RentReference] = None


class ListingDetail(BaseModel):
    """The detail page: the listing and the market evidence behind its score."""

    model_config = ConfigDict(extra="allow")

    listing: ListingFull
    # Oldest first; a single level is a price that never moved under our watch.
    price_history: list[PriceLevel] = []
    sales: list[dict[str, Any]] = []
    cells: list[dict[str, Any]] = []
    trend: Optional[PriceTrend] = None
    comparables: Optional[Any] = None
    rents: Optional[RentMarket] = Field(
        None, description="Pour une location : les loyers alentour")


RiskStatus = Literal["high", "low", "none", "unknown", "error"]


class RiskLine(BaseModel):
    """One Géorisques family, as the page states it."""

    kind: str
    label: str
    scope: Literal["commune", "point"] = Field(
        description="`commune` : donnée communale ; `point` : mesurée autour de la position (floutée)")
    status: RiskStatus = Field(
        description="high : à regarder ; low : faible ; none : rien de recensé ; "
                    "unknown : réponse sans le champ attendu ; error : source en panne")
    level: Optional[str] = Field(None, description="Le niveau tel que Géorisques le nomme")
    count: Optional[int] = None
    details: list[str] = []
    error: Optional[str] = None


class NearbyPlace(BaseModel):
    name: Optional[str] = None
    distance_m: int


class NearbyCategory(BaseModel):
    """One kind of place (gare, collège…): how many in the radius, the nearest few."""

    key: str
    label: str
    radius_m: int
    count: int
    nearest: list[NearbyPlace] = []


class EnvironsLocation(BaseModel):
    lat: Optional[float] = None
    lng: Optional[float] = None
    insee_code: Optional[str] = None
    city: Optional[str] = None
    blurred: bool = Field(True, description="La position d'une annonce est floutée par le site")


class SourceStatus(BaseModel):
    name: str
    ok: bool
    error: Optional[str] = None


class Environs(BaseModel):
    """What is around a listing: risks, transport, schools, health, shops."""

    listing_id: str
    location: EnvironsLocation
    risks: list[RiskLine] = []
    transports: list[NearbyCategory] = []
    schools: list[NearbyCategory] = []
    health: list[NearbyCategory] = []
    shops: list[NearbyCategory] = []
    sources: list[SourceStatus] = []
    notes: list[str] = []


class PurchaseBudget(BaseModel):
    """Financing an ad on sale: the payment, and each assumption as a figure."""

    price: int
    down_payment: int
    down_payment_assumed: bool = Field(description="Aucun apport donné : 10 % du prix")
    loan_amount: int
    monthly_payment: int = Field(description="Crédit et assurance, par mois")
    monthly_credit: int
    monthly_insurance: int
    interest_total: int
    insurance_total: int
    credit_cost: int = Field(description="Intérêts et assurance sur la durée")
    notary_fees: int
    guarantee_fees: int
    income_required: int = Field(description="Revenu net mensuel avant impôt")
    years: int
    rate_pct: float
    rate_indicative: bool = Field(description="Taux par défaut du serveur, pas celui d'une banque")
    insurance_pct: float
    notary_pct: float
    guarantee_pct: float
    debt_ratio_pct: float
    new_build: bool
    warnings: list[str] = []


class RentBudget(BaseModel):
    """The income a rent asks for (income ≥ `income_multiple` × rent)."""

    rent: int
    income_multiple: int
    income_required: int = Field(description="Revenu net mensuel avant impôt")


class ListingBudget(BaseModel):
    """What an ad costs to finance; `purchase` or `rent` is set, as `kind` says."""

    listing_id: str
    kind: Literal["purchase", "rent"]
    purchase: Optional[PurchaseBudget] = None
    rent: Optional[RentBudget] = None


class OfferLine(BaseModel):
    """One step from the nearby sales to the target; the amounts add up to it."""

    key: Literal["sales", "works", "asking", "time", "cuts", "rounding"]
    label: str
    amount: Optional[int] = Field(None, description="En euros, signé ; absent quand rien n'est compté")
    detail: str
    source: Optional[str] = None
    assumed: bool = Field(False, description="Une hypothèse, pas une mesure")


class OfferAdvice(BaseModel):
    """What to offer for an ad on sale. An estimate, never above the asking price."""

    opening: int = Field(description="Première offre")
    target: int = Field(description="Offre visée : la somme des lignes")
    ceiling: int = Field(description="Plafond à ne pas dépasser")
    price: int = Field(description="Prix affiché")
    position: Literal["below", "at", "above"] = Field(
        description="Le prix affiché, travaux compris, contre les ventes proches")
    gap_pct: float = Field(description="Écart du prix affiché, travaux compris, aux ventes proches ; "
                                       "négatif en dessous")
    verdict: str
    confidence: Literal["medium", "high"] = Field(description="Sous `medium`, aucun prix n'est donné")
    n_sales: int
    radius_m: int
    margin_pct: float = Field(description="Précision de la médiane des ventes, en ± %")
    works: int = Field(description="Travaux saisis par le lecteur ; 0 : non comptés")
    lines: list[OfferLine]
    checks: list[str] = Field(description="À vérifier avant d'offrir, non compté dans le prix")
    assumptions: list[str]


class ListingOffer(BaseModel):
    """« Prix d'offre conseillé » : `advice`, ou la raison (`reason`) de son absence."""

    listing_id: str
    status: Literal["advice", "refused"]
    reason: Optional[str] = None
    advice: Optional[OfferAdvice] = None


class ApiError(BaseModel):
    detail: str


class Chip(BaseModel):
    """One removable filter pill. `value` is set for keyword chips (one per term)."""

    field: str
    label: str
    value: Optional[str] = None


class ParsedQuery(BaseModel):
    filters: dict[str, Any]
    chips: list[Chip]


# ------------------------------------------------------------------ agents

TOOL_NAME = r"^[a-z_]{1,40}$"


class AgentOut(BaseModel):
    id: str
    name: str
    initials: str
    color: str
    description: str
    instructions: str
    tools: Optional[list[str]] = None  # None = every tool the site allows
    model: Optional[str] = None
    system: bool  # provided with the site: read-only
    # The general agent: it consults specialists, and its conversations choose their model.
    consults: bool = False
    # Questions to try, for the provided agents; a personal agent has none.
    examples: list[str] = []
    created_at: int


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field("", max_length=300)
    instructions: str = Field("", max_length=8000)
    tools: Optional[list[Annotated[str, StringConstraints(pattern=TOOL_NAME)]]] = Field(
        None, max_length=40)
    model: Optional[str] = Field(None, max_length=120)
    color: Optional[str] = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


class AgentPatch(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    description: Optional[str] = Field(None, max_length=300)
    instructions: Optional[str] = Field(None, max_length=8000)
    tools: Optional[list[Annotated[str, StringConstraints(pattern=TOOL_NAME)]]] = Field(
        None, max_length=40)
    all_tools: bool = False  # `tools: null` cannot say « every tool » in a patch
    model: Optional[str] = Field(None, max_length=120)
    color: Optional[str] = Field(None, pattern=r"^#[0-9a-fA-F]{6}$")


class AgentTool(BaseModel):
    name: str
    description: str


# --------------------------------------------------------------------- map


class FurnishingSide(BaseModel):
    """The rentals announced as furnished, or as unfurnished. `n` always
    counts them; the figures are null under three ads (`yields.MIN_RENTS`),
    and `yield_pct` also where the block has no sale price to compare with."""
    n: int
    rent_ppsqm: Optional[float] = None
    rent_median: Optional[float] = None
    yield_pct: Optional[float] = None
    sale_basis: Optional[str] = None


class ByFurnishing(BaseModel):
    """The two sides of a rent figure over all rentals. An ad that does not
    say is in neither: `n` of the figure less both sides' counts them."""
    furnished: FurnishingSide
    unfurnished: FurnishingSide


_REFERENCE = ("Locations : loyer estimé au m² (Carte des loyers), charges comprises ; "
              "`median_ppsqm` reste la médiane de nos annonces")


class CommuneOut(BaseModel):
    code_commune: str
    commune: Optional[str] = None
    sales: int
    rents: Optional[int] = None
    by_furnishing: Optional[ByFurnishing] = None
    median_ppsqm: Optional[float] = None
    reference_ppsqm: Optional[float] = Field(None, description=_REFERENCE)
    lat: float
    lng: float
    ads: int


class DepartmentOut(BaseModel):
    """A département of the overview: its €/m² and its active ads, all of
    them, not only those in the box; `lat`/`lng` place its label inside its
    outline, `bbox` (west, south, east, north) is the outline's extent."""
    code: str
    nom: str
    sales: int
    rents: Optional[int] = None
    by_furnishing: Optional[ByFurnishing] = None
    median_ppsqm: Optional[float] = None
    reference_ppsqm: Optional[float] = Field(None, description=_REFERENCE)
    ads: int
    lat: float
    lng: float
    bbox: list[float]


class MapZone(BaseModel):
    communes: int
    departments: int = 0
    sales: int
    rents: Optional[int] = None
    by_furnishing: Optional[ByFurnishing] = None
    ads: int
    median_ppsqm: Optional[float] = None
    reference_ppsqm: Optional[float] = Field(None, description=_REFERENCE)


class MapReference(BaseModel):
    """What the estimated rents of the map stand for: a flat of `surface` m²,
    charges included."""
    source: str
    year: Optional[int] = None  # a file imported by hand may come without one
    surface: float
    furnished: bool = Field(description="true : loyer non meublé augmenté de `premium_pct`")
    premium_pct: Optional[float] = Field(
        None, description="Prime nationale du meublé comprise dans les loyers, en %")


class CommunesMap(BaseModel):
    """GeoJSON FeatureCollection (res-8 cells tagged with their commune) plus
    the commune list and the legend's six classes. `too_wide`: wider than a
    region, no commune is drawn; `features` are then the outlines of the
    départements it touches, listed in `departments`.

    Rentals: `properties.value` is the estimated rent (`reference_ppsqm`) where
    the commune has one, else the median of our ads (`median_ppsqm`), as
    `properties.value_source` says (`reference`, `ads` or null)."""
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[dict[str, Any]]
    communes: list[CommuneOut]
    departments: list[DepartmentOut] = []
    breaks: list[float]
    too_wide: bool
    truncated: bool = False
    value_kind: str
    zone: Optional[MapZone] = None
    reference: Optional[MapReference] = Field(
        None, description="Loyers estimés de la carte ; absent si aucune valeur affichée n'en vient")
    # Rentals only: the side asked for, and what the figures mix.
    furnished: Optional[bool] = None
    caveats: list[str] = []


class MapListing(BaseModel):
    """One pin of the map: enough to label it and open the ad."""
    id: str
    title: Optional[str] = None
    price: Optional[float] = None
    kind: Literal["for_sale", "for_rent"]
    furnished: Optional[bool] = None
    property_type: Optional[str] = None
    surface: Optional[float] = None
    rooms: Optional[int] = None
    city: Optional[str] = None
    lat: float
    lng: float


class MapListings(BaseModel):
    """The active ads of the box that match the filters, newest first, capped
    (`truncated`, `total` counting them all). `too_wide`: wider than a country,
    nothing is pinned."""
    listings: list[MapListing]
    total: int
    truncated: bool
    too_wide: bool


class MapPoi(BaseModel):
    """A train station or a school of the proximity reference."""
    kind: Literal["station", "school"]
    name: str
    lat: float
    lng: float
    levels: list[Literal["maternelle", "elementaire", "college", "lycee"]] = []
    public: Optional[bool] = None


class MapPois(BaseModel):
    """The stations and schools of the box (`too_wide`: none past a town's
    width). `available` is false when the DVF file predates build_pois.py."""
    places: list[MapPoi]
    too_wide: bool
    truncated: bool
    available: bool


class Place(BaseModel):
    name: str
    bbox: list[float] = Field(min_length=4, max_length=4)
    lat: float
    lng: float


SectionKind = Literal["all", "apartment", "house"]


class SectionsMap(BaseModel):
    """GeoJSON FeatureCollection of cadastral sections coloured by their median
    €/m² (`properties.value`), and the legend's six classes. `available` is
    false when the DVF file predates the sections build."""
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[dict[str, Any]]
    breaks: list[float]
    kind: SectionKind
    too_wide: bool
    truncated: bool
    available: bool
    value_kind: str


class ZonePrices(BaseModel):
    n: int
    p25: Optional[float] = None
    median: Optional[float] = None
    p75: Optional[float] = None


class ZoneYear(BaseModel):
    year: int
    n: int
    median: Optional[float] = None


class ZoneEvolution(BaseModel):
    years: list[ZoneYear]
    change_pct: Optional[float] = None
    from_year: Optional[int] = None
    to_year: Optional[int] = None


class ZoneDpe(BaseModel):
    scope: Literal["commune", "section_bbox"]
    counts: dict[str, int]
    total: int
    passoires_pct: Optional[float] = None


class ZoneRents(BaseModel):
    scope: Literal["commune"]
    n: int
    median_ppsqm: Optional[float] = None
    median_rent: Optional[float] = None
    dominant_type: Optional[str] = None
    # null when `furnished` was asked for: the figures are then that side's.
    by_furnishing: Optional[ByFurnishing] = None
    caveats: list[str] = []


class ZoneYield(BaseModel):
    scope: Literal["commune"]
    gross_yield_pct: Optional[float] = None
    sale_ppsqm: Optional[float] = None
    sale_basis: Optional[str] = None
    n_rents: int
    n_sales: int
    rent_source: Optional[str] = None
    by_furnishing: Optional[ByFurnishing] = None
    caveats: list[str] = []


class LivingCriterion(BaseModel):
    key: Literal["safety", "health", "shops", "leisure", "station"]
    label: str
    score: int


class SafetyIndicator(BaseModel):
    key: Literal["burglary", "violence", "theft", "damage"]
    label: str
    unit: str
    # Mean yearly rate; when `published` is false, that of the department's
    # communes too small for a figure of their own.
    rate: Optional[float] = None
    published: bool
    peers_rate: Optional[float] = None


class LivingSafety(BaseModel):
    from_year: int
    to_year: int
    indicators: list[SafetyIndicator]
    caveats: list[str]


class NearestHospital(BaseModel):
    name: Optional[str] = None
    distance_km: float


class LivingHealth(BaseModel):
    emergency: Optional[NearestHospital] = None
    maternity: Optional[NearestHospital] = None
    doctors_10k: Optional[float] = None
    peers_doctors_10k: Optional[float] = None


class MafranceRanking(BaseModel):
    """`score` as mafrance.app computes it, the lower the better; the rank is
    among the communes of the same size, 1 the best."""
    key: Literal["safety", "environment"]
    label: str
    score: int
    rank: int
    rank_of: int


class MafranceRankings(BaseModel):
    source: str
    url: str
    fetched_on: str
    rankings: list[MafranceRanking]
    caveats: list[str]


class Living(BaseModel):
    """What living in a commune is like, beside the communes of its size
    (`peers`). `score` and `rank` are Arpent's own, no official ranking; null
    under 2 000 inhabitants, and `unranked` says why."""
    code_commune: str
    population: Optional[int] = None
    peers: Optional[str] = None
    score: Optional[int] = None
    rank: Optional[int] = None
    rank_of: Optional[int] = None
    unranked: Optional[str] = None
    criteria: list[LivingCriterion]
    safety: LivingSafety
    health: LivingHealth
    mafrance: Optional[MafranceRankings] = None
    caveats: list[str]


class CoverageSource(BaseModel):
    site: str
    label: str
    ads: int


class FullRead(BaseModel):
    """The last time every ad of the area was read: how many, out of those the
    site announced."""
    at: int
    area: Literal["department", "zipcode", "city"]
    area_value: str
    read: Optional[int] = None
    announced: Optional[int] = None


class Coverage(BaseModel):
    """How well a commune is followed. `followed`: read whole in the last 30
    days, and something of it in the last 48 hours; `missing` says which of the
    two a `partial` lacks. It under-claims: a reading that may have left a part
    of the commune out does not count."""
    name: str
    kind: Literal["for_sale", "for_rent"]
    status: Literal["followed", "partial", "none"]
    missing: list[Literal["full_read", "fresh"]]
    ads: int
    new_ads: int = Field(description="annonces apparues depuis 7 jours")
    sources: list[CoverageSource]
    read_at: Optional[int] = None
    full_read: Optional[FullRead] = None
    delay_hours: Optional[float] = Field(
        None, description="délai médian entre la mise en ligne et la première lecture, "
                          "sur les annonces des 30 derniers jours ; null sous 5 annonces")
    comparables: int = Field(description="ventes DVF, ou loyers relevés depuis un an")
    daily_reading: bool = Field(
        description="une recherche avec alerte sur cette ville y fait relire les annonces chaque jour")
    caveats: list[str]


class ZoneDoctors(BaseModel):
    radius_m: int
    n: int


class ZoneOut(BaseModel):
    code: str
    type: Literal["section", "commune"]
    label: str
    commune: Optional[str] = None
    code_commune: str
    found: bool
    lat: Optional[float] = None
    lng: Optional[float] = None
    bbox: Optional[list[float]] = None
    prices: Optional[ZonePrices] = None
    evolution: Optional[ZoneEvolution] = None
    dpe: Optional[ZoneDpe] = None
    rents: Optional[ZoneRents] = None
    yield_: Optional[ZoneYield] = Field(None, alias="yield")
    living: Optional[Living] = None
    doctors: Optional[ZoneDoctors] = None
    # Source → message, for the sources that failed on this zone.
    errors: dict[str, str]

    model_config = {"populate_by_name": True}


class CompareTab(BaseModel):
    key: str
    label: str
    available: bool
    source: Optional[str] = None
    reason: Optional[str] = None


class ZoneCompare(BaseModel):
    kind: SectionKind
    furnished: Optional[bool] = None
    zones: list[ZoneOut]
    tabs: list[CompareTab]


class BuildingParcel(BaseModel):
    idu: str
    section_code: Optional[str] = None
    code_insee: Optional[str] = None
    commune: Optional[str] = None
    section: Optional[str] = None
    numero: Optional[str] = None
    contenance_m2: Optional[int] = None


class BuildingZoning(BaseModel):
    document: str
    zone: Optional[str] = None
    zone_type: Optional[str] = None
    label_long: Optional[str] = None


class BuildingFacts(BaseModel):
    logements: Optional[int] = None
    niveaux: Optional[int] = None
    annee_construction: Optional[int] = None
    periode: Optional[str] = None
    usage: Optional[str] = None
    source: str


class MedianRef(BaseModel):
    code: str
    label: Optional[str] = None
    median_ppsqm: Optional[float] = None
    n: int


class BuildingDpe(BaseModel):
    etiquette_dpe: Optional[str] = None
    etiquette_ges: Optional[str] = None
    surface: Optional[float] = None
    conso_kwh_m2: Optional[float] = None
    energie: Optional[str] = None
    date: Optional[str] = None
    complement: Optional[str] = None


class BuildingFloor(BaseModel):
    floor: Optional[int] = None
    label: str
    items: list[BuildingDpe]


class BuildingDpeBlock(BaseModel):
    total: int
    floors: list[BuildingFloor]


class BuildingSale(BaseModel):
    date: str
    price: Optional[float] = None
    ppsqm: Optional[float] = None
    surface: Optional[float] = None
    type_local: Optional[str] = None
    lots: int


class BuildingSaleYear(BaseModel):
    year: int
    n: int
    median_ppsqm: Optional[float] = None
    sales: list[BuildingSale]


class BuildingSales(BaseModel):
    total: int
    years: list[BuildingSaleYear]
    # False when the parcel's sales cannot be read (no parcel id in DVF).
    available: bool


class BuildingSheet(BaseModel):
    lat: float
    lng: float
    id: str
    rnb_id: Optional[str] = None
    address: Optional[str] = None
    parcel: Optional[BuildingParcel] = None
    zoning: Optional[BuildingZoning] = None
    building: Optional[BuildingFacts] = None
    section_median: Optional[MedianRef] = None
    commune_median: Optional[MedianRef] = None
    dpe: BuildingDpeBlock
    sales: BuildingSales
    errors: dict[str, str]


# ---------------------------------------------------------------- accounts

LISTING_ID = r"^[A-Za-z0-9_.:-]+$"


class Plan(BaseModel):
    """What the account may use: the free offer, or the subscription (`appdb/plan.py`)."""

    # An admin has everything, like a subscriber.
    subscriber: bool
    # What « Tarifs » announces, in euros a month; no payment goes through the site.
    price_eur: int
    # Offered once to a free account, and given each month to a subscriber (0 = no limit).
    free_questions: int
    month_questions: int
    # The one ad whose suggested offer price a free account chose to see.
    offer_listing_id: Optional[str] = None


class Me(BaseModel):
    id: str
    email: str
    name: str
    is_admin: bool
    plan: Plan
    # Echoed in the X-CSRF-Token header of every write (see api/auth.py).
    csrf_token: str


# « Mon profil » : `assistant.profile.MAX_CHARS` (a test keeps them equal).
PROFILE_MAX = 4000


class ProfileOut(BaseModel):
    """What the person wrote about themselves, read by the assistant in every
    conversation; `updated_at` None when never written."""

    text: str
    updated_at: Optional[int] = None


class ProfileIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(max_length=PROFILE_MAX)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class RegisterIn(BaseModel):
    token: str = Field(max_length=100)
    email: str = Field(max_length=254)
    name: str = Field(default="", max_length=80)
    password: str = Field(max_length=256)


class PasswordIn(BaseModel):
    current_password: str = Field(max_length=256)
    new_password: str = Field(max_length=256)


class SessionOut(BaseModel):
    # A hash of the stored id, never the stored id (accounts.public_id).
    id: str
    created_at: int
    last_seen_at: int
    user_agent: Optional[str] = None
    current: bool


class ResetInfo(BaseModel):
    email: str
    expires_at: int


class ResetIn(BaseModel):
    token: str = Field(max_length=100)
    password: str = Field(max_length=256)


class ResetCreated(BaseModel):
    url: str
    expires_at: int


class InviteInfo(BaseModel):
    email: Optional[str] = None
    expires_at: int


class InviteIn(BaseModel):
    email: Optional[str] = Field(default=None, max_length=254)
    days: int = Field(default=7, ge=1, le=30)


class InviteCreated(BaseModel):
    token: str
    url: str
    expires_at: int


class MonthOut(BaseModel):
    """« Votre mois » : what was asked of the assistant this calendar month (UTC), and
    what it cost.

    A limit of 0 means none on that measure; `percent` is the fullest one. `once`:
    the questions of a free account, offered once and counted since the beginning."""

    questions: int
    limit_questions: int
    once: bool

    spent_usd: float
    tokens: int
    limit_usd: float
    limit_tokens: int
    percent: float
    resets_at: int


class UserOut(BaseModel):
    id: str
    email: str
    name: str
    is_admin: bool
    disabled: bool
    subscribed: bool
    created_at: int
    # The person's own override; None = the site default (see `month`).
    quota_questions: Optional[int] = None
    quota_usd: Optional[float] = None
    quota_tokens: Optional[int] = None
    month: Optional[MonthOut] = None


class UserPatch(BaseModel):
    """Admin edit of an account. A field left out is unchanged; a quota set to
    null goes back to the site default, 0 lifts that limit."""

    model_config = ConfigDict(extra="forbid")

    disabled: Optional[bool] = None
    is_admin: Optional[bool] = None
    subscribed: Optional[bool] = None
    quota_questions: Optional[int] = Field(default=None, ge=0, le=100_000)
    quota_usd: Optional[float] = Field(default=None, ge=0, le=100_000)
    quota_tokens: Optional[int] = Field(default=None, ge=0, le=10_000_000_000)


class PendingInvite(BaseModel):
    """An invitation not used yet. `id` is the token's hash, never the token."""

    id: str
    email: Optional[str] = None
    created_at: int
    expires_at: int


class ProviderStatus(BaseModel):
    name: str
    type: str
    models: list[str]
    # What the picker shows for each of `models`, in the same order.
    labels: list[str]
    # Whether each of `models` reads images (`vision`), in the same order.
    vision: list[bool] = []
    # Whether the variable its apiKey names is set; never the key itself (T7).
    key_set: bool


class McpStatus(BaseModel):
    ok: bool
    tools: int = 0


class PriceWatchStatus(BaseModel):
    """The worker's own re-reading of prices (worker/prices.py), today (UTC)."""

    last_pass_at: int
    favorites: int
    areas: int
    spent_usd: float
    ceiling_usd: float
    # Why it is not reading, or None.
    stopped: Optional[Literal["off", "invalid", "unconfigured", "unreachable", "ceiling",
                              "global_ceiling", "blocked"]] = None
    paused_until: Optional[int] = None


class ServiceStatus(BaseModel):
    """The admin's dashboard: what the site depends on, and what it spends."""

    release: Optional[str] = None
    providers: list[ProviderStatus]
    problems: list[str]
    default_model: Optional[str] = None
    mcp: McpStatus
    databases: dict[str, bool]
    brightdata_today_usd: float
    brightdata_max_usd: Optional[float] = None
    # None: no worker ever made a pass.
    price_watch: Optional[PriceWatchStatus] = None


class SpendLine(BaseModel):
    """What the assistant spent over a period: in total, for an agent, or for a run."""

    label: str = Field(max_length=120)
    calls: int
    input_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    output_tokens: int
    # Cache reads over every input token the model read (0 to 1).
    cache_rate: float
    cost_usd: float


class RunSpend(SpendLine):
    """A background run: the agent it was asked of, and how it ended."""

    id: str = Field(max_length=32)
    status: str = Field(max_length=10)
    created_at: int


class SpendReport(BaseModel):
    days: int
    total: SpendLine
    agents: list[SpendLine]
    runs: list[RunSpend]


class BrightDataField(BaseModel):
    """One credential as the admin page sees it: never a secret in full."""

    key: str
    secret: bool
    set: bool
    source: Optional[Literal["env", "site"]] = None
    hint: Optional[str] = None


class BrightDataBackends(BaseModel):
    unlocker: bool
    residential: bool
    datacenter: bool


class BrightDataStatus(BaseModel):
    encryption_ready: bool
    readable: bool
    fields: list[BrightDataField]
    backends: BrightDataBackends


_ZONE = r"^[A-Za-z0-9_-]{0,64}$"
_PRINTABLE = r"^[!-~]{0,200}$"  # printable ASCII, no space: no stray newline in a header


class BrightDataIn(BaseModel):
    """A partial update: a key left out is unchanged, an empty string clears it."""

    model_config = ConfigDict(extra="forbid")

    token: Optional[str] = Field(None, max_length=200, pattern=_PRINTABLE)
    zone: Optional[str] = Field(None, max_length=64, pattern=_ZONE)
    customer: Optional[str] = Field(None, max_length=40, pattern=r"^(hl_[A-Za-z0-9]{4,32})?$")
    residential_zone: Optional[str] = Field(None, max_length=64, pattern=_ZONE)
    residential_password: Optional[str] = Field(None, max_length=200, pattern=_PRINTABLE)
    datacenter_zone: Optional[str] = Field(None, max_length=64, pattern=_ZONE)
    datacenter_password: Optional[str] = Field(None, max_length=200, pattern=_PRINTABLE)
    max_usd_per_day: Optional[str] = Field(None, max_length=8,
                                           pattern=r"^(\d{1,5}(\.\d{1,2})?)?$")


class BrightDataTestIn(BaseModel):
    kind: Literal["unlocker", "residential", "datacenter"]


class BrightDataTestOut(BaseModel):
    ok: bool
    duration_ms: int
    detail: str


class ProviderTestIn(BaseModel):
    model: str = Field(min_length=1, max_length=200)


class ModelRenameIn(BaseModel):
    """A configured model given another name at its provider (`openrouter/x:free`
    → `x`): the same settings, prices and label, under the provider's new slug."""

    model: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=100)
    # The name the picker shows; omitted, the model keeps the one it had.
    label: Optional[str] = Field(None, min_length=1, max_length=40)
    # Whether it reads images; omitted, the model keeps the setting it had.
    vision: Optional[bool] = None


class ProviderTestOut(BaseModel):
    ok: bool
    duration_ms: int
    error: Optional[str] = None


class SavedListing(BaseModel):
    """What the sidebar shows of a favourite or a recent view."""

    id: str = Field(max_length=64, pattern=LISTING_ID)
    title: Optional[str] = Field(default=None, max_length=200)
    price: Optional[float] = Field(default=None, ge=0, allow_inf_nan=False)
    kind: Optional[Literal["for_sale", "for_rent", "car"]] = None
    # Only a photo URL the image proxy would accept is stored.
    image: Optional[str] = Field(default=None, max_length=2048, pattern=r"^https://")
    city: Optional[str] = Field(default=None, max_length=100)


# « À étudier », « À contacter », « Visite », « Offre », « Compromis », « Écarté ».
FavoriteStage = Literal["to_review", "to_contact", "visit", "offer", "agreement", "discarded"]
NOTE_MAX = 4000
# What the columns hold: Postgres integers are 32 bits (January 2038, in seconds).
_INT32_MAX = 2_147_483_647


class FavoriteOut(SavedListing):
    """A favourite, and where it stands in the purchase project: `price` is what
    it cost when it was added."""

    stage: FavoriteStage
    note: str
    visit_at: Optional[int] = Field(None, description="Visite prévue (secondes Unix)")
    offer_amount: Optional[int] = Field(None, description="Montant de l'offre, en euros")
    # The price as last read, and when; None when the ad left the base.
    price_now: Optional[float] = None
    checked_at: Optional[int] = None


class FavoritePatch(BaseModel):
    """Absent fields stay as they are; `null` clears the visit or the offer."""

    stage: Optional[FavoriteStage] = None
    note: Optional[str] = Field(None, max_length=NOTE_MAX)
    visit_at: Optional[int] = Field(None, ge=0, le=_INT32_MAX)
    offer_amount: Optional[int] = Field(None, ge=1, le=1_000_000_000)


class AlertSettings(BaseModel):
    """What the person is told by e-mail beyond their saved searches."""

    favorites_email: bool


# How often the « veille IA » runs a saved search live, in hours.
WatchEvery = Literal[1, 3, 6, 12, 24]


class SavedSearchIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    # The explorer's URL query, e.g. « city=La+Ciotat&q=vue+mer&vue=carte ».
    query: str = Field(max_length=2000)
    # Ticked in the save dialog: switch the veille on straight away, watching
    # new ads, price drops or both, every `watch_every_h` hours.
    watch: bool = False
    alert_new: bool = False
    alert_price_drop: bool = False
    # A copy of the alerts by e-mail.
    alert_email: bool = False
    watch_every_h: WatchEvery = 24


class SavedSearchOut(SavedSearchIn):
    id: str
    created_at: int
    # When the veille last ran the search live; None until its first run.
    watched_at: Optional[int] = None


class SearchAlertsIn(BaseModel):
    """Absent fields stay as they are."""

    alert_new: Optional[bool] = None
    alert_price_drop: Optional[bool] = None
    alert_email: Optional[bool] = None
    watch: Optional[bool] = None
    watch_every_h: Optional[WatchEvery] = None


class NotificationOut(BaseModel):
    id: int
    kind: Literal["new_listing", "price_drop", "ai_pick", "gone"]
    listing_id: str
    title: str
    detail: str
    search_id: Optional[str] = None
    search_name: str
    created_at: int
    read: bool


class NotificationsOut(BaseModel):
    unread: int
    items: list[NotificationOut]


class NotificationsRead(BaseModel):
    """Mark these as read — or every one when `ids` is absent."""

    ids: Optional[list[int]] = Field(None, max_length=500)


class ModelOut(BaseModel):
    """A model of `providers.yaml` as the picker shows it — no URL, no key, no price:
    only its price relative to the others, from 0 (free) to 3 (the dearest)."""

    id: str
    label: str
    provider: str
    tools: bool
    # It reads images: a pasted image reaches it, not only its name.
    vision: bool = False
    default: bool
    price_level: int


class ModelsOut(BaseModel):
    models: list[ModelOut]
    # The model the specialists run on when a conversation has not chosen one
    # (providers.yaml's council_model); None: the conversation's own model.
    council_default: Optional[str] = None
    # Why the assistant is off or partial, for admins (empty for others).
    problems: list[str] = []


class ChatOut(BaseModel):
    id: str
    title: str
    model: Optional[str] = None
    council_model: Optional[str] = None
    agent_id: Optional[str] = None
    created_at: int
    updated_at: int
    pending: bool = False  # an answer is being written (or waits in the queue)


class ChatIn(BaseModel):
    title: Optional[str] = Field(None, min_length=1, max_length=120)


class ChatCreate(ChatIn):
    agent_id: Optional[str] = Field(None, pattern=r"^[a-f0-9]{32}$", description=(
        "Absent : l'agent général, qui consulte les spécialistes. `null` : l'assistant seul, "
        "avec tous les outils du site et sans spécialiste."))


class Consulted(BaseModel):
    """A specialist the general agent really asked: who, what, and the tools it ran."""

    agent: str
    name: str
    initials: str
    color: str
    question: str
    ok: bool
    tools: list[str] = []


class ToolUse(BaseModel):
    name: str
    ok: bool
    duration_ms: int
    # Only on a consultation (`consult_agents`); empty when it was refused or cut short.
    consulted: list[Consulted] = []


class DocumentRef(BaseModel):
    """A document as a chat message names it (it may since have been deleted)."""

    id: str
    name: str
    # A pasted image: the page shows it, not just its name.
    image: bool = False


class SearchCriteria(BaseModel):
    """What a person filled in the assistant's search form. Same keys and
    bounds as `assistant.ui_tools.criteria` (a test keeps them equal)."""

    model_config = ConfigDict(extra="forbid")

    transaction: Optional[Literal["buy", "rent"]] = None
    property_type: Optional[Literal["apartment", "house", "land", "building", "parking"]] = None
    place: Optional[str] = Field(None, max_length=80)
    # 0: the town alone.
    radius_km: Optional[int] = Field(None, ge=0, le=100)
    # A price, or a monthly rent for a rental.
    budget_max: Optional[float] = Field(None, ge=1, le=50_000_000)
    surface_min: Optional[float] = Field(None, ge=1, le=100_000)
    rooms_min: Optional[int] = Field(None, ge=1, le=20)
    # A rental's: true = furnished, false = unfurnished, absent = either.
    furnished: Optional[bool] = None
    goal: Optional[Literal["main_residence", "rental_investment"]] = None
    notes: Optional[str] = Field(None, max_length=300)


class ChatMessageOut(BaseModel):
    id: int
    role: str
    content: str
    tools: list[ToolUse] = []
    blocks: list[dict[str, Any]] = []
    documents: list[DocumentRef] = []
    # A question sent from the search form: the criteria behind its words.
    search_form: Optional[SearchCriteria] = None
    # The answer was cut short (stopped by the person, or past its time).
    stopped: bool = False
    created_at: int


class CashflowLot(BaseModel):
    """One lot of a property let piece by piece, as the person gives it. No
    source: a lot the same as one of the card keeps that one's (read in the
    ad, with its quote, or estimated); any other is the person's own."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    kind: Literal["logement", "garage", "local", "autre"]
    label: Optional[str] = Field(None, max_length=60)
    rent_monthly: float = Field(description="Loyer hors charges du lot")
    charges_monthly: Optional[float] = Field(None, description="Charges récupérables en plus")


class CashflowFigures(BaseModel):
    """One property's figures for the cash-flow, as `present_cashflow` takes
    them: a figure left out gets the calculator's stated default. The ranges
    are checked by the calculator itself (`tools.cashflow`), whose refusal is
    the 400's `detail`."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    price: float = Field(description="Prix d'achat, en euros")
    rent_monthly: Optional[float] = Field(
        None, description="Loyer mensuel, hors charges sauf `rent_charges_monthly` ; "
        "obligatoire sans `lots`, refusé avec")
    rent_charges_monthly: Optional[float] = Field(
        None, description="Charges récupérables comprises dans `rent_monthly`, retirées")
    lots: Optional[list[CashflowLot]] = Field(
        None, min_length=1, max_length=30, description="Au lieu de `rent_monthly` : un loyer par lot")
    units: Optional[int] = Field(None, description="Logements d'un immeuble vendu entier")
    property_type: Optional[Literal["apartment", "house", "building"]] = None
    surface: Optional[float] = Field(None, description="m² habitables, de tous les logements")
    insee: Optional[str] = Field(
        None, pattern="^[0-9][0-9AB][0-9]{3}$",
        description="Commune : taxe foncière estimée si `property_tax_annual` manque")
    furnished: Optional[bool] = Field(
        None, description="État auquel correspond le loyer : true meublé, false non meublé, "
        "null inconnu. Connu, les régimes de l'autre état sont comparés avec un loyer ajusté")
    furnished_premium_pct: Optional[float] = Field(
        None, description="Prime du meublé en %, 0 à 100 ; par défaut celle de la commune "
        "(`insee`), sinon la moyenne nationale")
    works_cost: Optional[float] = Field(None, description="Travaux à l'achat")
    works_financed: Optional[bool] = Field(None, description="Travaux dans le prêt (défaut)")
    property_tax_annual: Optional[float] = None
    co_ownership_annual: Optional[float] = None
    insurance_annual: Optional[float] = None
    maintenance_pct: Optional[float] = None
    management_pct: Optional[float] = None
    vacancy_months: Optional[float] = None
    unpaid_pct: Optional[float] = None
    furniture_cost: Optional[float] = None
    down_payment: Optional[float] = None
    monthly_payment: Optional[float] = Field(None, description="Mensualité connue du crédit")
    tax_regime: Optional[Literal["micro_foncier", "reel", "lmnp_micro", "lmnp_reel"]] = None
    tax_bracket_pct: Optional[int] = None
    years: Optional[int] = None
    rate_pct: Optional[float] = None
    new_build: Optional[bool] = None


class PendingOut(BaseModel):
    """The answer being written while nobody watches the stream."""

    status: str  # queued | running
    created_at: int
    started_at: Optional[int] = None


class ChatDetail(BaseModel):
    chat: ChatOut
    messages: list[ChatMessageOut]
    pending: Optional[PendingOut] = None
    # Why the last question got no answer (the site stopped, the model refused it).
    failure: Optional[str] = None


DocumentId = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{32}$")]


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    model: Optional[str] = Field(None, max_length=120)
    # The specialists' model, kept on the conversation: absent = the one already chosen,
    # "" = the default, else a model of `model_ids()`.
    council_model: Optional[str] = Field(None, max_length=120)
    # Documents joined with « + » (lot 8): yours only, three at most.
    document_ids: list[DocumentId] = Field(default_factory=list, max_length=3)
    # Sent from the assistant's search form: `text` says it for people, this for the model.
    search_form: Optional[SearchCriteria] = None


# The keys of documents.categories.CATEGORIES (a test keeps them equal).
DocumentCategory = Literal["revenus", "financement", "epargne", "bien", "autre"]


class DocumentOut(BaseModel):
    id: str
    name: str
    size: int
    pages: int
    chars: int
    truncated: bool
    # Why the assistant cannot read it (scan, password…); None = readable.
    error: Optional[str] = None
    created_at: int
    # Knowledge base (lot 16): offered to the assistant in every conversation.
    memory: bool = False
    category: DocumentCategory = "autre"
    note: str = ""
    # application/pdf, or image/png, image/jpeg, image/gif, image/webp.
    media_type: str = "application/pdf"
    # Pasted in a chat and not kept: absent from the Documents page.
    chat_only: bool = False


class DocumentPatch(BaseModel):
    """A field left out is unchanged."""

    model_config = ConfigDict(extra="forbid")

    memory: Optional[bool] = None
    category: Optional[DocumentCategory] = None
    note: Optional[str] = Field(None, max_length=200)


# ------------------------------------------------------------ agent runs


class RunIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    model: Optional[str] = Field(None, max_length=120)


class RunOut(BaseModel):
    id: str
    agent_id: Optional[str] = None
    chat_id: Optional[str] = None  # the conversation the answer is written in
    question: str
    status: str  # queued | running | done | error | stopped
    error: Optional[str] = None
    created_at: int
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    # Made by a schedule: the occurrence (epoch seconds) it answers.
    schedule_id: Optional[str] = None
    scheduled_for: Optional[int] = None
    # Dollars spent by its model calls; None while it made none.
    cost_usd: Optional[float] = None


# ------------------------------------------------------------ schedules


class ScheduleIn(BaseModel):
    agent_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    question: str = Field(min_length=1, max_length=4000)
    model: Optional[str] = Field(None, max_length=120)
    days: list[int] = Field(min_length=1, max_length=7)  # ISO weekdays: 1 = lundi … 7 = dimanche
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")  # HH:MM, in `tz`
    tz: str = Field("Europe/Paris", max_length=64)


class SchedulePatch(BaseModel):
    active: bool  # false = pause, true = resume


class ScheduleOut(BaseModel):
    id: str
    agent_id: str
    agent_name: str
    question: str
    model: Optional[str] = None
    days: list[int]  # ISO weekdays, sorted
    time: str  # HH:MM, in `tz`
    tz: str
    active: bool
    next_run_at: Optional[int] = None  # epoch seconds; None while paused
    last_fired_at: Optional[int] = None
    skipped: Optional[str] = None  # why the last occurrence made no run
    last_run: Optional[RunOut] = None  # the run the last occurrence made


class PushKeyOut(BaseModel):
    # The VAPID applicationServerKey, base64url; None while push is not configured.
    public_key: Optional[str] = None


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200, pattern=r"^[A-Za-z0-9_=-]+$")
    auth: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_=-]+$")


class PushSubscriptionIn(BaseModel):
    """What `PushSubscription.toJSON()` gives in the browser."""

    endpoint: str = Field(max_length=1000)
    keys: PushKeys


class PushUnsubscribeIn(BaseModel):
    endpoint: str = Field(max_length=1000)
