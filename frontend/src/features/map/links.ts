import type { Commune } from '../../api/client'
import type { MapKind } from '../../api/map'

/**
 * The explorer's city filter is a substring match on the ad's town, and ads
 * say « Paris », not « Paris 15e Arrondissement ».
 */
export function cityName(commune: string): string {
  return commune.replace(/\s+\d+(?:er|e|eme)?\s+arrondissement$/i, '')
}

export function explorerHref(commune: Commune, kind: MapKind, filters: Record<string, string>) {
  const params = new URLSearchParams({ ...filters, kind })
  params.set('city', cityName(commune.commune ?? ''))
  return `/annonces?${params.toString()}`
}
