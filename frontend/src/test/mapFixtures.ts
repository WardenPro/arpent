import type { ByFurnishing } from '../api/client'
import type { BuildingSheet, CompareTab, Coverage, Living, Zone, ZoneCompare } from '../api/map'

/** Test fixtures shared by the panel tests and the page test. */

export const TABS: CompareTab[] = [
  ['prix', 'Prix', true],
  ['evolution', 'Évolution', true],
  ['loyers', 'Loyers', true],
  ['rendement', 'Rendement', true],
  ['cadre_de_vie', 'Cadre de vie', true],
  ['securite', 'Sécurité', true],
  ['sante', 'Santé', true],
  ['negociation', 'Négociation', false],
  ['tension', 'Tension', false],
  ['dpe', 'DPE', true],
  ['vacance', 'Vacance', false],
  ['revenus', 'Revenus', false],
  ['taxe_fonciere', 'Taxe foncière', false],
].map(([key, label, available]) => ({
  key: key as string,
  label: label as string,
  available: available as boolean,
  source: available ? 'source' : null,
  reason: available ? null : 'donnée non disponible',
}))

/** Enough furnished ads for figures, too few of the others. */
export const SPLIT: ByFurnishing = {
  furnished: {
    n: 12,
    rent_ppsqm: 18.2,
    rent_median: 850,
    yield_pct: 5.1,
    sale_basis: 'appartements',
  },
  unfurnished: { n: 2, rent_ppsqm: null, rent_median: null, yield_pct: null, sale_basis: null },
}

const RATE = 'pour 1 000 habitants'

/** Nancy: read whole on 12 December 2026, and again two days later. */
export const COVERAGE: Coverage = {
  name: 'Nancy',
  kind: 'for_sale',
  status: 'followed',
  missing: [],
  ads: 57,
  new_ads: 4,
  sources: [
    { site: 'leboncoin', label: 'Leboncoin', ads: 55 },
    { site: 'seloger', label: 'SeLoger', ads: 2 },
  ],
  read_at: Date.UTC(2026, 11, 14, 12) / 1000,
  full_read: {
    at: Date.UTC(2026, 11, 12, 12) / 1000,
    area: 'city',
    area_value: 'nancy',
    read: 57,
    announced: 57,
  },
  delay_hours: 4.2,
  comparables: 1204,
  daily_reading: false,
  caveats: ['Le suivi est mesuré sur Leboncoin.'],
}

/** Bordeaux: ranked, every figure published. */
export const LIVING: Living = {
  code_commune: '33063',
  population: 267991,
  peers: 'communes de plus de 100 000 habitants',
  score: 49,
  rank: 23,
  rank_of: 39,
  unranked: null,
  criteria: [
    { key: 'safety', label: 'Sécurité', score: 12 },
    { key: 'health', label: 'Santé', score: 76 },
    { key: 'shops', label: 'Commerces et restaurants', score: 100 },
    { key: 'leisure', label: 'Sport, culture et loisirs', score: 3 },
    { key: 'station', label: 'Gare', score: 53 },
  ],
  safety: {
    from_year: 2023,
    to_year: 2025,
    indicators: [
      {
        key: 'burglary',
        label: 'Cambriolages de logement',
        unit: 'pour 1 000 logements',
        rate: 8.44,
        published: true,
        peers_rate: 5.2,
      },
      { key: 'theft', label: 'Vols sans violence', unit: RATE, rate: 36.4, published: true },
    ],
    caveats: ['faits enregistrés'],
  },
  health: {
    emergency: { name: 'Hôpital Saint-André', distance_km: 0.6 },
    maternity: { name: null, distance_km: 11.1 },
    doctors_10k: 16.9,
    peers_doctors_10k: 11.4,
  },
  mafrance: {
    source: 'mafrance.app',
    url: 'https://mafrance.app/classements',
    fetched_on: '2026-12-23',
    rankings: [
      { key: 'safety', label: 'Sécurité', score: 315, rank: 29, rank_of: 39 },
      { key: 'environment', label: 'Environnement', score: 91, rank: 1, rank_of: 39 },
    ],
    caveats: ['un site indépendant'],
  },
  caveats: ['classement calculé par Arpent'],
}

/** A village: estimated crime figures, no rank, unknown to mafrance.app. */
export const VILLAGE: Living = {
  ...LIVING,
  code_commune: '01001',
  population: 800,
  peers: null,
  score: null,
  rank: null,
  rank_of: null,
  unranked: 'moins de 2 000 habitants',
  criteria: [],
  safety: {
    ...LIVING.safety,
    indicators: [
      { ...LIVING.safety.indicators[0]!, rate: 4, published: false, peers_rate: null },
      { ...LIVING.safety.indicators[1]!, rate: null, published: false },
    ],
    caveats: ['faits enregistrés', 'non publié ici'],
  },
  health: { emergency: null, maternity: null, doctors_10k: 0, peers_doctors_10k: null },
  mafrance: null,
  caveats: [],
}

export function zone(code: string, extra: Partial<Zone> = {}): Zone {
  return {
    code,
    type: code.length === 10 ? 'section' : 'commune',
    label: code,
    commune: 'Bordeaux',
    code_commune: code.slice(0, 5),
    found: true,
    lat: 44.835,
    lng: -0.575,
    bbox: [-0.58, 44.83, -0.57, 44.84],
    prices: { n: 24, p25: 4400, median: 4975, p75: 5300 },
    evolution: {
      years: [
        { year: 2021, n: 5, median: 5000 },
        { year: 2022, n: 6, median: 4800 },
        { year: 2024, n: 7, median: 4400 },
      ],
      change_pct: -12,
      from_year: 2021,
      to_year: 2024,
    },
    dpe: {
      scope: 'section_bbox',
      counts: { A: 1, B: 4, C: 20, D: 30, E: 25, F: 12, G: 8 },
      total: 100,
      passoires_pct: 20,
    },
    rents: {
      scope: 'commune',
      n: 5,
      median_ppsqm: 16.5,
      median_rent: 640,
      dominant_type: null,
      caveats: [],
    },
    yield: {
      scope: 'commune',
      gross_yield_pct: 4.2,
      sale_ppsqm: 4700,
      sale_basis: 'tous logements',
      n_rents: 5,
      n_sales: 300,
      caveats: [],
    },
    living: LIVING,
    doctors: { radius_m: 650, n: 7 },
    errors: {},
    ...extra,
  }
}

export const COMPARE: ZoneCompare = {
  kind: 'all',
  zones: [
    zone('33063000HT', { label: 'Bordeaux · section HT' }),
    zone('33281', {
      label: 'Mérignac',
      commune: 'Mérignac',
      prices: { n: 3, p25: 3000, median: 3100, p75: 3200 },
      evolution: { years: [{ year: 2023, n: 3, median: 3100 }], change_pct: null },
      dpe: {
        scope: 'commune',
        counts: { A: 0, B: 0, C: 50, D: 50, E: 0, F: 0, G: 0 },
        total: 100,
        passoires_pct: 0,
      },
      rents: { scope: 'commune', n: 0, caveats: [] },
      yield: { scope: 'commune', gross_yield_pct: null, n_rents: 0, n_sales: 3, caveats: [] },
      doctors: { radius_m: 2000, n: 1 },
    }),
  ],
  tabs: TABS,
}

export const SHEET: BuildingSheet = {
  lat: 44.835,
  lng: -0.575,
  id: 'HVGQ9N7XQHN5',
  rnb_id: 'HVGQ9N7XQHN5',
  address: '84 Rue du Loup, 33000 Bordeaux',
  parcel: {
    idu: '33063000HT0012',
    section_code: '33063000HT',
    code_insee: '33063',
    commune: 'Bordeaux',
    section: 'HT',
    numero: '0012',
    contenance_m2: 412,
  },
  zoning: { document: 'PLU', zone: 'UA', zone_type: 'U', label_long: 'Zone urbaine' },
  building: {
    logements: 12,
    niveaux: 5,
    annee_construction: 1930,
    periode: 'avant 1948',
    usage: 'Résidentiel collectif',
    source: 'BDNB',
  },
  section_median: { code: '33063000HT', label: 'Bordeaux · section HT', median_ppsqm: 4932, n: 24 },
  commune_median: { code: '33063', label: 'Bordeaux', median_ppsqm: 4240, n: 900 },
  dpe: {
    total: 3,
    floors: [
      {
        floor: 0,
        label: 'Rez-de-chaussée',
        items: [
          {
            etiquette_dpe: 'D',
            etiquette_ges: 'B',
            surface: 25,
            conso_kwh_m2: 277,
            energie: 'Électricité',
            date: '2025-08-01',
            complement: null,
          },
          {
            etiquette_dpe: 'C',
            etiquette_ges: null,
            surface: 40,
            conso_kwh_m2: null,
            energie: null,
            date: '2024-01-01',
            complement: null,
          },
        ],
      },
      {
        floor: 2,
        label: '2e étage',
        items: [
          {
            etiquette_dpe: 'E',
            etiquette_ges: 'C',
            surface: 60,
            conso_kwh_m2: 300,
            energie: 'Gaz naturel',
            date: '2023-05-01',
            complement: null,
          },
        ],
      },
    ],
  },
  sales: {
    total: 3,
    available: true,
    years: [
      {
        year: 2025,
        n: 1,
        median_ppsqm: 4500,
        sales: [
          {
            date: '2025-08-20',
            price: 117000,
            ppsqm: 4500,
            surface: 26,
            type_local: 'Appartement',
            lots: 1,
          },
        ],
      },
      {
        year: 2024,
        n: 2,
        median_ppsqm: 4400,
        sales: [
          {
            date: '2024-03-10',
            price: 176000,
            ppsqm: 4400,
            surface: 40,
            type_local: 'Appartement, Dépendance',
            lots: 2,
          },
          {
            date: '2024-04-11',
            price: 50000,
            ppsqm: null,
            surface: null,
            type_local: null,
            lots: 1,
          },
        ],
      },
    ],
  },
  errors: {},
}
