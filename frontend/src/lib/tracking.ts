import { ApiError, type Favorite, type FavoriteStage } from '../api/client'

/** The stages of a purchase, in the order they come. A new favourite starts at the first. */
export const STAGES: [FavoriteStage, string][] = [
  ['to_review', 'À étudier'],
  ['to_contact', 'À contacter'],
  ['visit', 'Visite'],
  ['offer', 'Offre'],
  ['agreement', 'Compromis'],
  ['discarded', 'Écarté'],
]

/** What the server accepts (arpent/api/schemas.py): beyond, it answers 422. */
export const NOTE_MAX = 4000
export const OFFER_MAX = 1_000_000_000

/** The person wrote something on this favourite, that removing it would delete. */
export function hasTracking(f: Pick<Favorite, 'note' | 'visit_at' | 'offer_amount'>): boolean {
  return Boolean(f.note?.trim()) || f.visit_at != null || f.offer_amount != null
}

const visit = new Intl.DateTimeFormat('fr-FR', {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
  hour: '2-digit',
  minute: '2-digit',
})

/** « sam. 9 janv. 2027, 14:30 », on the reader's clock. */
export function formatVisit(epochSeconds: number): string {
  return visit.format(epochSeconds * 1000)
}

const two = (n: number) => String(n).padStart(2, '0')

/** A visit as a `datetime-local` field holds it: « 2027-01-09T14:30 », on the reader's clock. */
export function visitField(epochSeconds: number | null | undefined): string {
  if (epochSeconds == null) return ''
  const d = new Date(epochSeconds * 1000)
  const day = `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
  return `${day}T${two(d.getHours())}:${two(d.getMinutes())}`
}

/** The years a visit can be in: a year being typed (« 0202 ») is none of them. */
const FIRST_YEAR = 2000
const LAST_YEAR = 2037

/** What the field says: a date, `null` when it is empty, `undefined` when it is not a date yet. */
export function readVisit(field: string): number | null | undefined {
  if (field === '') return null
  const at = new Date(field)
  const year = at.getFullYear()
  return year >= FIRST_YEAR && year <= LAST_YEAR ? Math.floor(at.getTime() / 1000) : undefined
}

/** An amount in whole euros, `null` when the field is empty, `undefined` when it is not one. */
export function readOffer(field: string): number | null | undefined {
  // « 230 000 € », as one writes it.
  const text = field.replace(/[\s€]/g, '')
  if (text === '') return null
  const amount = Number(text)
  return /^\d+$/.test(text) && amount >= 1 && amount <= OFFER_MAX ? amount : undefined
}

/** Why a save failed: what the server said, or that it said nothing. */
export function refusal(error: Error): string {
  return error instanceof ApiError ? error.message : 'le serveur ne répond pas'
}
