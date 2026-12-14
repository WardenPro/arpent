import type { MapPoi } from '../../api/client'
import type { Bbox } from '../../api/map'
import { distance } from './map/measure'

/** A station or a school, with how far it is from the ad. */
export type Near = MapPoi & { distance_m: number }

// Half the box asked for around the ad: about 8 km each way. Once padded by
// `useMapPois` it stays under the width the server refuses as too wide.
const HALF_LAT = 0.07
const HALF_LNG = 0.1
/** How many schools the map of an ad shows: the nearest ones. */
export const SCHOOLS_SHOWN = 3

/** The box around an ad in which its stations and schools are looked for. */
export function boxAround(lat: number, lng: number): Bbox {
  return [lng - HALF_LNG, lat - HALF_LAT, lng + HALF_LNG, lat + HALF_LAT]
}

/** The nearest station and the nearest schools of an ad, nearest first. */
export function nearest(
  pois: MapPoi[],
  lat: number,
  lng: number,
): { station: Near | null; schools: Near[] } {
  const sorted = pois
    .map((p) => ({ ...p, distance_m: distance([lng, lat], [p.lng, p.lat]) }))
    .sort((a, b) => a.distance_m - b.distance_m)
  return {
    station: sorted.find((p) => p.kind === 'station') ?? null,
    schools: sorted.filter((p) => p.kind === 'school').slice(0, SCHOOLS_SHOWN),
  }
}

/** What a pin says on the map: « Gare », « Collège », « Lycée », « École ». */
export function pinName(p: Pick<MapPoi, 'kind' | 'levels'>): string {
  if (p.kind === 'station') return 'Gare'
  const level = p.levels?.[0]
  return level === 'college' ? 'Collège' : level === 'lycee' ? 'Lycée' : 'École'
}
