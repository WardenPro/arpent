import type { Environs, ListingFull, NearbyCategory } from '../../api/client'
import { confidenceLabel, formatCount, formatDistance, formatPpsqm } from '../../lib/format'

/**
 * « Profil du bien » — eight notes out of 100 that sum an ad up at a glance,
 * each computed from what the page already loaded and states elsewhere: the ad
 * with its market position, and its « Environs ».
 *
 * Three rules hold for every axis:
 * - without its data an axis is not scored (`score: null`): neither 0 nor 50;
 * - `basis` is the raw fact behind the note, or why there is none;
 * - there is no overall note: eight notes of different natures do not add up.
 *
 * Computed here rather than on the server: the two answers it reads are loaded
 * apart (a slow Overpass must not hold the price), nothing else needs these
 * notes yet, and a pure function is the easiest thing to test.
 */
export interface Axis {
  key: string
  label: string
  /** 0 to 100, the higher the better; null when the data to score it is missing. */
  score: number | null
  /** The raw fact behind the note, or why there is none. */
  basis: string
  /** How the note is computed, as the page states it. */
  rule: string
}

type Row = Record<string, unknown>
// `Number.isFinite` is false for anything but a number: no coercion, no NaN.
const num = (v: unknown): number | null => (Number.isFinite(v) ? (v as number) : null)
const note = (v: number) => Math.round(Math.min(100, Math.max(0, v)))
const mean = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length
const best = (values: number[]) => Math.max(...values)

/** Points won or lost for each percent under or over the local market. */
export const POINTS_PER_PERCENT = 2.5

const PRICE_RULE =
  '50 au prix du marché, 2,5 points par pour cent d’écart : 100 à partir de 20 % dessous, 0 à partir de 20 % dessus.'

/** The ad's market position when it was scored: its gap, and what it rests on. */
function scored(listing: ListingFull) {
  const position = listing.market
  if (!position) return null
  const decote = num(position.decote_pct)
  if (decote === null) return null
  return { decote, confidence: position.confidence, reference: (position.market ?? {}) as Row }
}

function price(listing: ListingFull): Axis {
  const axis = { key: 'price', label: 'Prix', rule: PRICE_RULE }
  const market = scored(listing)
  if (!market) {
    return { ...axis, score: null, basis: 'pas de comparaison avec le marché pour cette annonce' }
  }
  const pct = Math.round(market.decote)
  // By the sign of the rounded gap: over the market, at its price, under it.
  const gap = [`${-pct} % au-dessus du marché`, 'au prix du marché', `${pct} % sous le marché`][
    Math.sign(pct) + 1
  ]!
  const median = formatPpsqm(num(market.reference.median_ppsqm))
  return {
    ...axis,
    score: note(50 + POINTS_PER_PERCENT * market.decote),
    basis: median ? `${gap}, médiane locale ${median}` : gap,
  }
}

// The estimate's own confidence label (arpent/scoring.py) → note.
const CONFIDENCE = new Map<unknown, number>([
  ['high', 100],
  ['medium', 60],
  ['low', 25],
])

const CONFIDENCE_RULE =
  'La confiance de l’estimation de marché (nombre de références, dispersion de leurs prix, ressemblance avec le bien) : haute 100, moyenne 60, faible 25.'

function confidence(listing: ListingFull): Axis {
  const axis = { key: 'confidence', label: 'Fiabilité', rule: CONFIDENCE_RULE }
  const none = { ...axis, score: null, basis: 'pas d’estimation de marché à qualifier' }
  // The confidence of an estimate that gave no gap qualifies nothing.
  const market = scored(listing)
  if (!market) return none
  const score = CONFIDENCE.get(market.confidence)
  if (score === undefined) return none
  const sample = num(market.reference.n_sales) ?? num(market.reference.n)
  const basis = `confiance ${confidenceLabel(market.confidence as string)}`
  return {
    ...axis,
    score,
    basis: sample === null ? basis : `${basis}, ${formatCount(sample, 'référence', 'références')}`,
  }
}

const LETTERS = 'ABCDEFG'
const letter = (v: string | null | undefined): string | null => {
  // A missing label reads « NULL » or « UNDEFINED »: no single letter either.
  const upper = String(v).trim().toUpperCase()
  return upper.length === 1 && LETTERS.includes(upper) ? upper : null
}

const ENERGY_RULE =
  'L’étiquette DPE de l’annonce, à pas égaux : A 100, B 83, C 67, D 50, E 33, F 17, G 0.'

function energy(listing: ListingFull): Axis {
  const axis = { key: 'energy', label: 'Énergie', rule: ENERGY_RULE }
  const dpe = letter(listing.dpe)
  if (dpe === null) return { ...axis, score: null, basis: 'DPE non renseigné dans l’annonce' }
  const ges = letter(listing.ges)
  return {
    ...axis,
    score: note(100 - (LETTERS.indexOf(dpe) * 100) / 6),
    basis: ges === null ? `DPE ${dpe}` : `DPE ${dpe}, GES ${ges}`,
  }
}

const UNAVAILABLE = 'risques et lieux à proximité indisponibles pour le moment'
const lower = (label: string) => label.toLocaleLowerCase('fr')

/** Under this many Géorisques families answered, their share says too little. */
export const MIN_RISK_FAMILIES = 3

const RISKS_RULE =
  'La part des familles de risques Géorisques qui ne sont pas « à regarder », parmi celles qui ont répondu (trois au moins).'

function risks(environs: Environs | undefined): Axis {
  const axis = { key: 'risks', label: 'Risques', rule: RISKS_RULE }
  if (!environs) return { ...axis, score: null, basis: UNAVAILABLE }
  const all = environs.risks
  if (all.length === 0) {
    return { ...axis, score: null, basis: 'ni position ni commune connues pour cette annonce' }
  }
  // `unknown` and `error` are families Géorisques said nothing about.
  const answered = all.filter((r) => r.status !== 'unknown' && r.status !== 'error')
  if (answered.length < MIN_RISK_FAMILIES) {
    const some = formatCount(answered.length, 'famille', 'familles')
    return {
      ...axis,
      score: null,
      basis: `Géorisques n’a répondu que pour ${some} sur ${all.length}`,
    }
  }
  const high = answered.filter((r) => r.status === 'high')
  const base =
    answered.length === all.length
      ? `${all.length} familles`
      : `${answered.length} familles renseignées sur ${all.length}`
  return {
    ...axis,
    score: note((100 * (answered.length - high.length)) / answered.length),
    basis:
      high.length === 0
        ? `rien à regarder sur ${base}`
        : `${high.length} à regarder sur ${base} : ${high.map((r) => lower(r.label)).join(', ')}`,
  }
}

/**
 * How close the nearest place of a category is, 100 at the door and 0 at the
 * edge of its search radius. 0 when the radius holds none; null when it holds
 * some but none with a distance (the server lists the named ones only).
 */
export function reach(category: NearbyCategory): number | null {
  const nearest = category.nearest[0]
  if (nearest) return Math.max(0, 100 * (1 - nearest.distance_m / category.radius_m))
  return category.count > 0 ? null : 0
}

// What a transport mode is worth at the door: a bus stop is not a station.
const MODE_WEIGHT = new Map([
  ['tram_stop', 0.85],
  ['bus_stop', 0.6],
])

const NEAR_RULE =
  'chacun vaut 100 à la porte et 0 à la limite de son rayon de recherche, en ligne droite'
const TRANSPORTS_RULE = `Le meilleur des modes : ${NEAR_RULE} (gare 3 km, métro et tramway 1 km, bus 500 m) ; un tramway compte pour 85 %, un bus pour 60 %.`
const SCHOOLS_RULE = `La moyenne des quatre niveaux (maternelle, primaire, collège, lycée) : ${NEAR_RULE} (1,5 km, 1,5 km, 2 km, 3 km) ; un niveau absent vaut 0.`
const SHOPS_RULE = `La moyenne du supermarché et de la boulangerie les plus proches : ${NEAR_RULE} (1 km) ; un absent vaut 0.`
const HEALTH_RULE = `La moyenne du médecin et de la pharmacie les plus proches : ${NEAR_RULE} (1 km) ; un absent vaut 0.`

type Group = 'transports' | 'schools' | 'shops' | 'health'

/** One axis from a group of « Environs » categories. */
function places(
  axis: Pick<Axis, 'label' | 'rule'> & { key: Group },
  environs: Environs | undefined,
  combine: (scores: number[]) => number,
): Axis {
  if (!environs) return { ...axis, score: null, basis: UNAVAILABLE }
  const categories = environs[axis.key]
  if (categories.length === 0) {
    const overpass = environs.sources.find((s) => s.name === 'overpass')
    const basis =
      overpass?.error === 'annonce sans coordonnées'
        ? 'position de l’annonce inconnue'
        : 'OpenStreetMap n’a pas répondu'
    return { ...axis, score: null, basis }
  }
  const scores = categories.flatMap((c) => {
    const r = reach(c)
    return r === null ? [] : [r * (MODE_WEIGHT.get(c.key) ?? 1)]
  })
  if (scores.length === 0) {
    return { ...axis, score: null, basis: 'des lieux à portée, mais sans distance connue' }
  }
  const found = categories.flatMap((c) =>
    c.nearest[0] ? [`${lower(c.label)} à ${formatDistance(c.nearest[0].distance_m)}`] : [],
  )
  const absent = categories.filter((c) => c.count === 0).map((c) => lower(c.label))
  const parts = [found.join(', ')]
  if (absent.length > 0) parts.push(`rien à portée pour : ${absent.join(', ')}`)
  return {
    ...axis,
    score: note(combine(scores)),
    basis: parts.filter(Boolean).join(' ; '),
  }
}

/**
 * The eight axes of an ad, always in this order (the radar's, clockwise from
 * the top). `environs` is undefined while it loads or when it failed: its
 * five axes are then not scored.
 */
export function profile(listing: ListingFull, environs?: Environs): Axis[] {
  return [
    price(listing),
    confidence(listing),
    energy(listing),
    risks(environs),
    places({ key: 'transports', label: 'Transports', rule: TRANSPORTS_RULE }, environs, best),
    places({ key: 'schools', label: 'Écoles', rule: SCHOOLS_RULE }, environs, mean),
    places({ key: 'shops', label: 'Commerces', rule: SHOPS_RULE }, environs, mean),
    places({ key: 'health', label: 'Santé', rule: HEALTH_RULE }, environs, mean),
  ]
}

// ------------------------------------------------------------ geometry

/**
 * Where a note falls on its axis, in a unit circle centred on 0,0 (y grows
 * downwards, as in SVG): axis 0 points up, the others follow clockwise.
 */
export function vertex(index: number, score: number, count: number): [number, number] {
  const angle = (2 * Math.PI * index) / count - Math.PI / 2
  const r = score / 100
  return [r * Math.cos(angle), r * Math.sin(angle)]
}

/**
 * The outline of the shape: one edge from each scored axis to the next scored
 * one, clockwise (a single edge between two notes). `gap` marks an edge that jumps over an axis without a note:
 * it is drawn dashed, the vertex it skips is not drawn at all.
 */
export function edges(scores: (number | null)[]): { from: number; to: number; gap: boolean }[] {
  const scored = scores.flatMap((s, i) => (s === null ? [] : [i]))
  if (scored.length < 2) return []
  const all = scored.map((from, k) => {
    const to = scored[(k + 1) % scored.length]!
    return { from, to, gap: (to - from + scores.length) % scores.length !== 1 }
  })
  // Two notes make one line, there and back: keep it once, solid if they are neighbours.
  return scored.length === 2 ? [all.find((e) => !e.gap) ?? all[0]!] : all
}
