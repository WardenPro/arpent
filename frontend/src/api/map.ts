import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, unwrap, type SearchFilters } from './client'

/** West, south, east, north — the order of the API's `bbox` parameter. */
export type Bbox = [number, number, number, number]
export type MapKind = 'for_sale' | 'for_rent'

/**
 * Three decimals (~100 m): a pan of a few pixels would otherwise be a new
 * cache key and a new request for the same communes.
 */
export function bboxParam(bbox: Bbox): string {
  return bbox.map((v) => v.toFixed(3)).join(',')
}

/** The rentals' side asked for; a sale has none. */
const sideOf = (kind: MapKind, furnished?: boolean) => (kind === 'for_rent' ? furnished : undefined)

export function useCommunes(bbox: Bbox | null, kind: MapKind, furnished?: boolean) {
  const key = bbox ? bboxParam(bbox) : ''
  const side = sideOf(kind, furnished)
  return useQuery({
    queryKey: ['map', 'communes', key, kind, side],
    // A box the map has already left (the drag went on, the market changed)
    // is cancelled rather than downloaded for nothing.
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/map/communes', {
          params: { query: { bbox: key, kind, furnished: side } },
          signal,
        }),
      ),
    enabled: bbox !== null,
    // Keep colours while panning, never across a change of market, units or rentals counted.
    placeholderData: (data, previous) =>
      previous?.queryKey[3] === kind && previous.queryKey[4] === side ? data : undefined,
  })
}

/**
 * From this zoom on, the map pins the ads themselves rather than one bubble
 * per commune: a few kilometres across, the server's cap is rarely reached.
 * The search bar centres a town at zoom 13, where the bubbles still lead to
 * the commune's panel.
 */
export const LISTINGS_ZOOM = 14

/** The ads of a box at street level; asked only once the map is zoomed in that far. */
export function useMapListings(
  bbox: Bbox | null,
  kind: MapKind,
  enabled: boolean,
  furnished?: boolean,
) {
  const key = bbox ? bboxParam(bbox) : ''
  const side = sideOf(kind, furnished)
  return useQuery({
    queryKey: ['map', 'listings', key, kind, side],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/map/listings', {
          params: { query: { bbox: key, kind, furnished: side } },
          signal,
        }),
      ),
    enabled: enabled && bbox !== null,
    placeholderData: (data, previous) =>
      previous?.queryKey[3] === kind && previous.queryKey[4] === side ? data : undefined,
  })
}

/**
 * The box asked for pins, a margin wider than the one shown: a small pan
 * keeps its pins (and its cache key) instead of dropping those at the edge.
 */
export function padBbox([w, s, e, n]: Bbox, ratio = 0.15): Bbox {
  const dx = (e - w) * ratio
  const dy = (n - s) * ratio
  return [w - dx, s - dy, e + dx, n + dy]
}

/**
 * Every ad of the explorer's search inside the box shown, one pin each and
 * at every zoom (the page groups the pins that overlap). Its sort and page
 * are the list's business, not the map's.
 */
export function useSearchPins(filters: SearchFilters, bbox: Bbox | null) {
  const rest: SearchFilters = { ...filters }
  delete rest.sort
  delete rest.page
  delete rest.page_size
  const kind: MapKind = rest.kind === 'for_rent' ? 'for_rent' : 'for_sale'
  const key = bbox ? bboxParam(padBbox(bbox)) : ''
  return useQuery({
    queryKey: ['map', 'pins', key, kind, rest],
    queryFn: () =>
      unwrap(api.GET('/api/v1/map/listings', { params: { query: { ...rest, kind, bbox: key } } })),
    // A car has no place on the price map: the route refuses that kind.
    enabled: bbox !== null && rest.kind !== 'car',
    placeholderData: (data, previous) => (previous?.queryKey[3] === kind ? data : undefined),
  })
}

/**
 * From this zoom on, the « Gares et écoles » layer is asked for: a town's
 * width, where the server stops refusing the box as too wide.
 */
export const POIS_ZOOM = 13

/** The stations and schools of the proximity search, in the box shown. */
export function useMapPois(bbox: Bbox | null, enabled: boolean) {
  const key = bbox ? bboxParam(padBbox(bbox)) : ''
  return useQuery({
    queryKey: ['map', 'pois', key],
    queryFn: () => unwrap(api.GET('/api/v1/map/pois', { params: { query: { bbox: key } } })),
    enabled: enabled && bbox !== null,
    placeholderData: keepPreviousData,
    // Rebuilt with DVF, a few times a year: no need to ask again within the session.
    staleTime: 10 * 60_000,
  })
}

export function fetchPlace(name: string) {
  return unwrap(api.GET('/api/v1/map/place', { params: { query: { name } } }))
}

// ------------------------------------------------- panneaux de la carte

type Schemas = import('./schema').components['schemas']
/** Population of the section medians and of the comparison's prices. */
export type SectionKind = 'all' | 'apartment' | 'house'
export type SectionsMap = Schemas['SectionsMap']
export type ZoneCompare = Schemas['ZoneCompare']
export type Zone = Schemas['ZoneOut']
export type Living = Schemas['Living']
export type Coverage = Schemas['Coverage']
export type CompareTab = Schemas['CompareTab']
export type BuildingSheet = Schemas['BuildingSheet']
export type BuildingFloor = Schemas['BuildingFloor']
export type BuildingSaleYear = Schemas['BuildingSaleYear']
export type LatLng = { lat: number; lng: number }

/**
 * « Zones comparables »: one to four zones (INSEE codes and/or cadastral
 * sections), the first being the reference. Adding a zone keeps the previous
 * answer on screen while the next one loads; `furnished` narrows the rents and
 * the yields, and the answer for the other rentals is not kept.
 */
export function useZoneCompare(codes: string[], kind: SectionKind = 'all', furnished?: boolean) {
  const key = codes.join(',')
  return useQuery({
    queryKey: ['map', 'zones', key, kind, furnished],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/map/zones/compare', {
          params: { query: { codes: key, kind, furnished } },
        }),
      ),
    enabled: codes.length > 0,
    placeholderData: (data, previous) => (previous?.queryKey[4] === furnished ? data : undefined),
    // Open data, rebuilt monthly at best: no need to ask again within the session.
    staleTime: 10 * 60_000,
  })
}

/** « Cadre de vie » of a commune: rebuilt twice a year, so never asked twice in a session. */
export function useLiving(insee: string) {
  return useQuery({
    queryKey: ['map', 'living', insee],
    queryFn: () => unwrap(api.GET('/api/v1/map/living/{insee}', { params: { path: { insee } } })),
    staleTime: Infinity,
  })
}

/** « Suivi des annonces » of a commune: read again when the panel opens anew. */
export function useCommuneCoverage(insee: string, kind: MapKind) {
  return useQuery({
    queryKey: ['coverage', 'insee', insee, kind],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/map/coverage/{insee}', { params: { path: { insee }, query: { kind } } }),
      ),
  })
}

/** « Fiche bâtiment » of the point, rounded to ~1 m so a jittery tap is one request. */
export function useBuilding(point: LatLng | null) {
  const lat = point ? Number(point.lat.toFixed(5)) : 0
  const lng = point ? Number(point.lng.toFixed(5)) : 0
  return useQuery({
    queryKey: ['map', 'building', lat, lng],
    queryFn: () => unwrap(api.GET('/api/v1/map/building', { params: { query: { lat, lng } } })),
    enabled: point !== null,
    staleTime: 10 * 60_000,
  })
}
