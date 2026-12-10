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

export function useCommunes(bbox: Bbox | null, kind: MapKind) {
  const key = bbox ? bboxParam(bbox) : ''
  return useQuery({
    queryKey: ['map', 'communes', key, kind],
    queryFn: () =>
      unwrap(api.GET('/api/v1/map/communes', { params: { query: { bbox: key, kind } } })),
    enabled: bbox !== null,
    // The previous colours stay on screen while the next box loads.
    placeholderData: keepPreviousData,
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
export function useMapListings(bbox: Bbox | null, kind: MapKind, enabled: boolean) {
  const key = bbox ? bboxParam(bbox) : ''
  return useQuery({
    queryKey: ['map', 'listings', key, kind],
    queryFn: () =>
      unwrap(api.GET('/api/v1/map/listings', { params: { query: { bbox: key, kind } } })),
    enabled: enabled && bbox !== null,
    // The pins of the previous box stay put while the next one loads.
    placeholderData: keepPreviousData,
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
    queryKey: ['map', 'pins', key, { ...rest, kind }],
    queryFn: () =>
      unwrap(api.GET('/api/v1/map/listings', { params: { query: { ...rest, kind, bbox: key } } })),
    // A car has no place on the price map: the route refuses that kind.
    enabled: bbox !== null && rest.kind !== 'car',
    // The pins of the previous box stay put while the next one loads.
    placeholderData: keepPreviousData,
  })
}

export function fetchPlace(name: string) {
  return unwrap(api.GET('/api/v1/map/place', { params: { query: { name } } }))
}
