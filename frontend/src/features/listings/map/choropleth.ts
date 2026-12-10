import type { Feature, FeatureCollection } from 'geojson'
import type { CommunesMap } from '../../../api/client'
import { useCommunes, type Bbox, type MapKind } from '../../../api/map'

/**
 * The €/m² choropleth under the explorer's pins, whatever cuts the land into
 * polygons. The map and its legend only read a `Choropleth`; where it comes
 * from is this file's business.
 *
 * Today the one source is the commune (`/api/v1/map/communes`: each commune
 * drawn as the H3 cells where it recorded sales). To plug in another — the
 * cadastral sections — add its name to `ChoroplethSource`, an adapter from
 * its API payload to `Choropleth` like `fromCommunes`, and one line in
 * `useChoropleth` calling its query hook with `enabled` set when it is the
 * source asked for. Nothing in the map or the page changes.
 */
export type ChoroplethSource = 'commune'

export const DEFAULT_SOURCE: ChoroplethSource = 'commune'

/** What the legend sums up about the box on screen. */
export interface ChoroplethZone {
  /** Sales-weighted €/m² over the box; null when nothing in it is priced. */
  medianPpsqm: number | null
  sales: number
  /** Priced units on screen: communes, sections… */
  units: number
}

export interface Choropleth {
  source: ChoroplethSource
  /** How a unit is named in the legend: singular, plural. */
  unit: [string, string]
  /**
   * Polygons. `properties.value` is the €/m² painted; an optional
   * `properties.cell_value` takes over from `STREET_ZOOM` (see palette.ts).
   */
  geojson: FeatureCollection
  /** Up to five cut points between the six colours of the palette. */
  breaks: number[]
  zone: ChoroplethZone | null
  /** The box is too wide for this source to draw: nothing is painted. */
  tooWide: boolean
  /** Dense box: only the busiest polygons were sent. */
  truncated: boolean
}

export interface ChoroplethState {
  data?: Choropleth
  /** The first box, or the next one, is on its way (the previous stays painted). */
  loading: boolean
  error: boolean
}

export function fromCommunes(map: CommunesMap): Choropleth {
  return {
    source: 'commune',
    unit: ['commune', 'communes'],
    geojson: {
      type: 'FeatureCollection',
      features: map.features as unknown as Feature[],
    },
    breaks: map.breaks,
    zone: map.zone
      ? {
          medianPpsqm: map.zone.median_ppsqm ?? null,
          sales: map.zone.sales,
          units: map.zone.communes,
        }
      : null,
    tooWide: map.too_wide,
    truncated: map.truncated,
  }
}

/** The choropleth of the box shown, from `source`; nothing is asked while `bbox` is null. */
export function useChoropleth(
  bbox: Bbox | null,
  kind: MapKind,
  source: ChoroplethSource = DEFAULT_SOURCE,
): ChoroplethState {
  const communes = useCommunes(source === 'commune' ? bbox : null, kind)
  return {
    data: communes.data ? fromCommunes(communes.data) : undefined,
    loading: communes.isFetching || (bbox !== null && communes.isPending),
    error: communes.isError,
  }
}
