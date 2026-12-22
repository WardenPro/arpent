import type { SearchField } from '../../api/chats'
import type { SearchCriteria } from '../../api/client'
import { fromChoice, furnishedLabel, toChoice, type FurnishedChoice } from '../../lib/furnished'
import { eur } from './money'

type Transaction = NonNullable<SearchCriteria['transaction']>
type PropertyType = NonNullable<SearchCriteria['property_type']>
type Goal = NonNullable<SearchCriteria['goal']>

export const TRANSACTIONS: [Transaction, string][] = [
  ['buy', 'Achat'],
  ['rent', 'Location'],
]
export const PROPERTY_TYPES: [PropertyType, string][] = [
  ['apartment', 'Appartement'],
  ['house', 'Maison'],
  ['land', 'Terrain'],
  ['building', 'Immeuble'],
  ['parking', 'Parking'],
]
export const GOALS: [Goal, string][] = [
  ['main_residence', 'Résidence principale'],
  ['rental_investment', 'Investissement locatif'],
]
/** The radius offered around a place; 0 is the town alone. */
export const RADII = [0, 5, 10, 20, 30, 50, 100]

export type NumberField = 'radius_km' | 'budget_max' | 'surface_min' | 'rooms_min'

/** Lowest, highest, whole number: the server's bounds (`ui_tools._BOUNDS`). */
export const BOUNDS: Record<NumberField, [number, number, boolean]> = {
  radius_km: [0, 100, true],
  budget_max: [1, 50_000_000, false],
  surface_min: [1, 100_000, false],
  rooms_min: [1, 20, true],
}
export const MAX_PLACE = 80
export const MAX_NOTES = 300

/** What the inputs hold: text, as typed. */
export interface Draft {
  transaction: Transaction | ''
  property_type: PropertyType | ''
  place: string
  radius_km: string
  budget_max: string
  surface_min: string
  rooms_min: string
  /** '' for either; only a rental has it. */
  furnished: FurnishedChoice
  goal: Goal | ''
  notes: string
}

const FIGURE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

/** A figure as a person types it (« 150 000 », « 62,5 »); a radius, 100 km at most, reads as its list's. */
const text = (v: number | null | undefined) =>
  v === null || v === undefined ? '' : FIGURE.format(v)

export function toDraft(c: SearchCriteria): Draft {
  return {
    transaction: c.transaction ?? '',
    property_type: c.property_type ?? '',
    place: c.place ?? '',
    radius_km: text(c.radius_km),
    budget_max: text(c.budget_max),
    surface_min: text(c.surface_min),
    rooms_min: text(c.rooms_min),
    furnished: toChoice(c.furnished),
    goal: c.goal ?? '',
    notes: c.notes ?? '',
  }
}

/** « 150 000 », « 62,5 » : spaces and a French comma are read as a number. */
export function parseNumber(raw: string): number | null {
  const s = raw.replace(/[\s\u00a0\u202f]/g, '').replace(',', '.')
  if (!s) return null
  return /^\d+(\.\d+)?$/.test(s) ? Number(s) : NaN
}

const ERRORS: Record<NumberField, string> = {
  radius_km: 'Un rayon de 0 à 100 km.',
  budget_max: 'Un montant de 1 à 50 000 000 €.',
  surface_min: 'Une surface de 1 à 100 000 m².',
  rooms_min: 'Un nombre entier de pièces, de 1 à 20.',
}

/** Whether furnished or not is a question here: a rental, of something one lives in. */
export const asksFurnished = (d: Draft) =>
  d.transaction === 'rent' && d.property_type !== 'land' && d.property_type !== 'parking'

/** The criteria the draft says, and what is wrong with it, by field. */
export function fromDraft(d: Draft): {
  criteria: SearchCriteria
  errors: Partial<Record<NumberField, string>>
} {
  const criteria: SearchCriteria = {}
  const errors: Partial<Record<NumberField, string>> = {}
  if (d.transaction) criteria.transaction = d.transaction
  if (d.property_type) criteria.property_type = d.property_type
  const place = d.place.trim().replace(/\s+/g, ' ')
  if (place) criteria.place = place
  for (const key of Object.keys(BOUNDS) as NumberField[]) {
    const n = parseNumber(d[key])
    if (n === null) continue
    const [low, high, whole] = BOUNDS[key]
    if (Number.isNaN(n) || n < low || n > high || (whole && !Number.isInteger(n))) {
      errors[key] = ERRORS[key]
      continue
    }
    criteria[key] = n
  }
  const furnished = asksFurnished(d) ? fromChoice(d.furnished) : undefined
  if (furnished !== undefined) criteria.furnished = furnished
  if (d.goal) criteria.goal = d.goal
  const notes = d.notes.trim()
  if (notes) criteria.notes = notes
  return { criteria, errors }
}

const label = <K extends string>(pairs: [K, string][], key: K) =>
  pairs.find(([k]) => k === key)?.[1] ?? key

/**
 * The criteria in one line, as the person's message in the conversation:
 * « Achat · appartement · Mulhouse (10 km) · 150 000 € max · 3 pièces min ».
 */
export function summary(c: SearchCriteria): string {
  const parts: string[] = []
  if (c.transaction) parts.push(label(TRANSACTIONS, c.transaction))
  if (c.property_type) parts.push(label(PROPERTY_TYPES, c.property_type).toLowerCase())
  if (c.place) parts.push(c.radius_km ? `${c.place} (${c.radius_km} km)` : c.place)
  if (c.budget_max) parts.push(`${eur(c.budget_max)}${c.transaction === 'rent' ? '/mois' : ''} max`)
  if (c.surface_min) parts.push(`${c.surface_min} m² min`)
  if (c.rooms_min) parts.push(`${c.rooms_min} pièce${c.rooms_min > 1 ? 's' : ''} min`)
  const furnished = furnishedLabel(c.furnished)
  if (furnished) parts.push(furnished.toLowerCase())
  if (c.goal) parts.push(label(GOALS, c.goal).toLowerCase())
  if (c.notes) parts.push(c.notes)
  const line = parts.join(' · ')
  return line.charAt(0).toUpperCase() + line.slice(1)
}

/** The fields the card shows, in its own order (the server already sorts them). */
export const FIELD_ORDER: SearchField[] = [
  'transaction',
  'property_type',
  'place',
  'budget_max',
  'surface_min',
  'rooms_min',
  'furnished',
  'goal',
  'notes',
]
