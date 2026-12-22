import type { ByFurnishing, FurnishingSide, MapReference } from '../../api/client'
import { formatCount, formatPpsqm } from '../../lib/format'

/** A place's rents: the estimate of the national map, and the median of our own ads. */
export interface RentFigures {
  reference_ppsqm?: number | null
  median_ppsqm?: number | null
  /** The ads that median is measured on. */
  rents?: number | null
}

export const rate = (v: number) => formatPpsqm(v, 'for_rent')!
/** « 17,9 €/m²/mois · 29 loyers »: the median of our ads, and how many it is measured on. */
export const ourAds = ({ median_ppsqm: median, rents }: RentFigures) =>
  `${rate(median!)} · ${formatCount(rents ?? 0, 'loyer', 'loyers')}`

/** A place's rents in words, the estimate first: what a label of the map says. */
export function rentText(name: string, place: RentFigures): string {
  const lines = [
    place.reference_ppsqm != null
      ? `loyer estimé ${rate(place.reference_ppsqm)}`
      : 'pas de loyer estimé',
  ]
  if (place.median_ppsqm != null) lines.push(`nos annonces ${ourAds(place)}`)
  return `${name} : ${lines.join(' ; ')}`
}

/** « Carte des loyers 2025 (ANIL), appartement de 52 m², charges comprises, non meublé ». */
export function sourceLine(r: MapReference): string {
  // A file imported by hand may not say its year.
  const year = r.year != null ? ` ${r.year}` : ''
  const premium = r.premium_pct != null ? ` (non meublé +${percent.format(r.premium_pct)} %)` : ''
  const state = r.furnished ? `meublé${premium}` : 'non meublé'
  return `Carte des loyers${year} (ANIL), appartement de ${surface.format(r.surface)} m², charges comprises, ${state}`
}
const percent = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })
const surface = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

const FIGURE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

/** Both sides in one line; the legend's title has the unit. */
export function sidesLine({ furnished, unfurnished }: ByFurnishing): string {
  if (furnished.rent_ppsqm == null && unfurnished.rent_ppsqm == null) {
    return 'Meublé ou non : pas assez d’annonces'
  }
  const figure = (side: FurnishingSide) =>
    side.rent_ppsqm == null ? '—' : FIGURE.format(side.rent_ppsqm)
  return `Meublé ${figure(furnished)} · Non meublé ${figure(unfurnished)}`
}
