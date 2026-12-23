import type { Living } from '../../api/map'
import { count } from './panels/format'

const oneDecimal = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

/** « 7,2 »: a rate, a number of doctors. */
export const figure = (v: number | null | undefined) => (v == null ? '—' : oneDecimal.format(v))

/** « 1er sur 39 », « 151e sur 349 ». */
export function rankOf(rank: number | null | undefined, of: number | null | undefined): string {
  if (rank == null || of == null) return '—'
  return `${count(rank)}${rank === 1 ? 'er' : 'e'} sur ${count(of)}`
}

/** « Hôpital Central · 0,6 km »: a hospital and how far it is, in a straight line. */
export function hospital(h: Living['health']['emergency']): string {
  if (!h) return 'non renseigné'
  return [h.name, `${oneDecimal.format(h.distance_km)} km`].filter(Boolean).join(' · ')
}
