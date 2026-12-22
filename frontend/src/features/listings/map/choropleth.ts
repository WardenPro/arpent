import type { Feature, FeatureCollection } from 'geojson'
import { useMemo } from 'react'
import type { ByFurnishing, CommunesMap, MapReference } from '../../../api/client'
import { useCommunes, type Bbox, type MapKind, type SectionsMap } from '../../../api/map'
import type { RentFigures } from '../../map/rents'
import { SECTIONS_MIN_ZOOM, useSections } from '../../map/sections'

/**
 * The €/m² choropleth under the explorer's pins, whatever cuts the land into
 * polygons. The map and its legend only read a `Choropleth`; where it comes
 * from is this file's business.
 *
 * Two sources: the commune (`/api/v1/map/communes`: each commune drawn as
 * the H3 cells where it recorded sales) and, zoomed in, the cadastral section
 * (`/api/v1/map/sections`: its real outline, coloured by its own median).
 * `useAutoSource` picks one from the zoom. Another source is a name here, an
 * adapter from its API payload to `Choropleth` like `fromCommunes`, and one
 * line in `useChoropleth`: nothing in the map or the page changes.
 */
export type ChoroplethSource = 'commune' | 'section'

export const DEFAULT_SOURCE: ChoroplethSource = 'commune'

/** What the legend sums up about the box on screen. */
export interface ChoroplethZone {
  /** Sales-weighted €/m² over the box; null when nothing in it is priced. */
  medianPpsqm: number | null
  sales: number
  /** Rentals only: the national estimate, over the box. */
  referencePpsqm?: number
  rents?: number
  /** The rents of each side, furnished or not; none for sales, or once one side is asked for. */
  byFurnishing?: ByFurnishing | null
  /** Priced units on screen: communes, sections… */
  units: number
}

/** The rents of one commune, and how those of our ads split between furnished and not. */
export interface CommuneRents extends RentFigures {
  split?: ByFurnishing | null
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
  /** Rentals only: the side asked for, unset for all of them. */
  furnished?: boolean
  /** What the rents mix or leave out, in the server's words. */
  caveats?: string[]
  /** Rentals only: the national estimates painted; none, and the rents are our ads'. */
  reference?: MapReference
  /** Rentals only, by commune code. */
  rents?: Map<string, CommuneRents>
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
          referencePpsqm: map.zone.reference_ppsqm ?? undefined,
          rents: map.zone.rents ?? undefined,
          byFurnishing: map.zone.by_furnishing ?? undefined,
          units: map.zone.communes,
        }
      : null,
    furnished: map.furnished ?? undefined,
    caveats: map.caveats,
    reference: map.reference ?? undefined,
    rents: new Map(
      map.communes.flatMap((c) =>
        c.by_furnishing || map.reference
          ? [
              [
                c.code_commune,
                {
                  reference_ppsqm: c.reference_ppsqm,
                  median_ppsqm: c.median_ppsqm,
                  rents: c.rents,
                  split: c.by_furnishing,
                },
              ] as const,
            ]
          : [],
      ),
    ),
    tooWide: map.too_wide,
    truncated: map.truncated,
  }
}

/**
 * The median €/m² over the sections on screen, each section counting for its
 * sales: the median of the sales, read off their sections' medians.
 */
function weightedMedian(units: { value: number; sales: number }[]): number | null {
  const sorted = units.filter((u) => u.sales > 0).sort((a, b) => a.value - b.value)
  const total = sorted.reduce((s, u) => s + u.sales, 0)
  let seen = 0
  for (const u of sorted) {
    seen += u.sales
    if (seen * 2 >= total) return u.value
  }
  return null
}

export function fromSections(map: SectionsMap): Choropleth {
  const features = map.features as unknown as Feature[]
  const priced = features.flatMap((f) => {
    const value = Number(f.properties?.value)
    const sales = Number(f.properties?.sales) || 0
    return f.properties?.value != null && Number.isFinite(value) ? [{ value, sales }] : []
  })
  return {
    source: 'section',
    unit: ['section', 'sections'],
    geojson: { type: 'FeatureCollection', features },
    breaks: map.breaks,
    // The API sends no summary for sections: the legend's is summed up here.
    zone:
      features.length > 0
        ? {
            medianPpsqm: weightedMedian(priced),
            sales: priced.reduce((s, u) => s + u.sales, 0),
            units: features.length,
          }
        : null,
    tooWide: map.too_wide,
    truncated: map.truncated,
  }
}

/**
 * Which source paints the box: the sections from `SECTIONS_MIN_ZOOM` on,
 * wherever the DVF file has them (`available`) and the box holds some; the
 * communes otherwise — zoomed out, on a file built before the sections, in
 * a box too wide or empty of sections. The communes stay painted while the
 * first sections load, so the map never goes blank on the switch.
 */
export function useAutoSource(bbox: Bbox | null, zoom: number): ChoroplethSource {
  const close = zoom >= SECTIONS_MIN_ZOOM
  const sections = useSections(close ? bbox : null)
  const data = close ? sections.data : undefined
  return data?.available && !data.too_wide && data.features.length > 0 ? 'section' : 'commune'
}

/** The choropleth of the box shown, from `source`; nothing is asked while `bbox` is null. */
export function useChoropleth(
  bbox: Bbox | null,
  kind: MapKind,
  source: ChoroplethSource = DEFAULT_SOURCE,
  furnished?: boolean,
): ChoroplethState {
  const communes = useCommunes(source === 'commune' ? bbox : null, kind, furnished)
  const sections = useSections(source === 'section' ? bbox : null)
  const query = source === 'section' ? sections : communes
  // A new object makes MapLibre reload every polygon, even on a row hover.
  const data = useMemo(
    () =>
      source === 'section'
        ? sections.data && fromSections(sections.data)
        : communes.data && fromCommunes(communes.data),
    [source, sections.data, communes.data],
  )
  return {
    data,
    loading: query.isFetching || (bbox !== null && query.isPending),
    error: query.isError,
  }
}
