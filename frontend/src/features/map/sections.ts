import type { ExpressionSpecification } from '@maplibre/maplibre-gl-style-spec'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import type { GeoJSONSource, Map as MapLibreMap } from 'maplibre-gl'
import { api, unwrap } from '../../api/client'
import { bboxParam, type Bbox, type SectionKind, type SectionsMap } from '../../api/map'
import { MISSING, PALETTE } from './palette'

/**
 * The cadastral-section choropleth (« 33063000HT »), ready to plug into any
 * MapLibre map: `useSections` fetches the visible box, `addSectionsLayer`
 * declares the source and layers once (call it again after a style reload),
 * `setSectionsData` repaints. Colours are the commune map's six classes, so
 * both legends read the same.
 *
 *     const sections = useSections(bbox, 'all')
 *     map.on('style.load', () => addSectionsLayer(map))
 *     useEffect(() => setSectionsData(map, sections.data, selected), [sections.data, selected])
 *     map.on('click', SECTIONS_FILL, (e) => onSelect(e.features?.[0]?.properties?.code))
 */

export const SECTIONS_SOURCE = 'sections'
export const SECTIONS_FILL = 'sections-fill'
export const SECTIONS_LINE = 'sections-line'
export const SECTIONS_SELECTED = 'sections-selected'

/** Below this zoom a section is a few pixels: the commune map reads better. */
export const SECTIONS_MIN_ZOOM = 12

const EMPTY = { type: 'FeatureCollection' as const, features: [] }

export function useSections(bbox: Bbox | null, kind: SectionKind = 'all') {
  const key = bbox ? bboxParam(bbox) : ''
  return useQuery({
    queryKey: ['map', 'sections', key, kind],
    queryFn: () =>
      unwrap(api.GET('/api/v1/map/sections', { params: { query: { bbox: key, kind } } })),
    enabled: bbox !== null,
    placeholderData: keepPreviousData,
  })
}

/** Six quantile classes on `value` (the section median); grey for no median. */
export function sectionFill(breaks: number[]): ExpressionSpecification {
  const value: ExpressionSpecification = ['to-number', ['get', 'value']]
  const classes: (number | string)[] = [PALETTE[0]!]
  breaks.forEach((b, i) => classes.push(b, PALETTE[Math.min(i + 1, PALETTE.length - 1)]!))
  const coloured =
    breaks.length > 0
      ? (['step', value, ...classes] as unknown as ExpressionSpecification)
      : PALETTE[0]!
  return ['case', ['==', ['get', 'value'], null], MISSING, coloured] as ExpressionSpecification
}

type LayerOptions = {
  /** Insert under this layer (labels, say); on top when absent. */
  beforeId?: string
  opacity?: number
  minzoom?: number
}

/** Declares the source and its three layers; a second call is a no-op. */
export function addSectionsLayer(map: MapLibreMap, options: LayerOptions = {}) {
  if (map.getSource(SECTIONS_SOURCE)) return
  const { beforeId, opacity = 0.6, minzoom = SECTIONS_MIN_ZOOM } = options
  map.addSource(SECTIONS_SOURCE, { type: 'geojson', data: EMPTY, promoteId: 'code' })
  map.addLayer(
    {
      id: SECTIONS_FILL,
      type: 'fill',
      source: SECTIONS_SOURCE,
      minzoom,
      paint: { 'fill-color': sectionFill([]), 'fill-opacity': opacity },
    },
    beforeId,
  )
  map.addLayer(
    {
      id: SECTIONS_LINE,
      type: 'line',
      source: SECTIONS_SOURCE,
      minzoom,
      paint: { 'line-color': '#ffffff', 'line-opacity': 0.35, 'line-width': 0.6 },
    },
    beforeId,
  )
  map.addLayer(
    {
      id: SECTIONS_SELECTED,
      type: 'line',
      source: SECTIONS_SOURCE,
      minzoom,
      filter: ['==', ['get', 'code'], ''],
      paint: { 'line-color': '#ffffff', 'line-width': 2 },
    },
    beforeId,
  )
}

/** New data (or none) and the outlined section; safe before `addSectionsLayer`. */
export function setSectionsData(
  map: MapLibreMap,
  data: SectionsMap | undefined,
  selected: string | null = null,
) {
  const source = map.getSource(SECTIONS_SOURCE) as GeoJSONSource | undefined
  if (!source) return
  source.setData((data ?? EMPTY) as unknown as Parameters<GeoJSONSource['setData']>[0])
  map.setPaintProperty(SECTIONS_FILL, 'fill-color', sectionFill(data?.breaks ?? []))
  map.setFilter(SECTIONS_SELECTED, ['==', ['get', 'code'], selected ?? ''])
}

export function removeSectionsLayer(map: MapLibreMap) {
  for (const id of [SECTIONS_SELECTED, SECTIONS_LINE, SECTIONS_FILL])
    if (map.getLayer(id)) map.removeLayer(id)
  if (map.getSource(SECTIONS_SOURCE)) map.removeSource(SECTIONS_SOURCE)
}
