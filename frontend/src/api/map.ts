import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { api, unwrap } from './client'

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

export function fetchPlace(name: string) {
  return unwrap(api.GET('/api/v1/map/place', { params: { query: { name } } }))
}
