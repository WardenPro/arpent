import type { ReactNode } from 'react'
import type { Bbox, MapKind } from '../../../api/map'
import type { ChoroplethSource, CommuneRents } from './choropleth'

/** The tools bar: « sélection » (pins, clicks) or the ruler. */
export type MapTool = 'select' | 'measure'

/** A priced polygon of the choropleth: a commune, or a cadastral section. */
export interface MapZone {
  source: ChoroplethSource
  /** INSEE code (« 54395 ») or section code (« 54395000AB »). */
  code: string
  /** « Nancy », « Nancy · section AB ». */
  label: string
  /** The €/m² it is painted with; null when it has no median. */
  value: number | null
  /** The rents of a commune, over the box shown. */
  rents?: CommuneRents
  /** The map is painted with the national estimates of the rents. */
  estimated?: boolean
}

/** Where the reader clicked on the map, outside any pin. */
export interface MapClick {
  lng: number
  lat: number
  /** The map's zoom at the click. */
  zoom: number
  /** The priced polygon under the click, when the prices are shown and one is there. */
  zone?: MapZone
}

/** What the panels may need to know about the map they float over. */
export interface MapContext {
  /** The box shown (west, south, east, north); null until the map has drawn. */
  bbox: Bbox | null
  zoom: number
  kind: MapKind
  /** The last click on the map outside a pin, while the « sélection » tool is on. */
  click: MapClick | null
  /** The ads selected on the map (a pin, or a group too tight to split). */
  selected: string[]
}

/**
 * The places the explorer's map keeps for the panels written alongside it
 * (`features/map/panels/`). Each is a render function, called with the map's
 * current state; return null to leave the place empty. Nothing is drawn, and
 * no room is taken, for a slot left undefined.
 */
export interface MapSlots {
  /** « Zones comparables »: floats top left, under the zoom and compass buttons. */
  comparables?: (map: MapContext) => ReactNode
  /** « Fiche bâtiment »: on the right, under the buttons and toggles. */
  building?: (map: MapContext) => ReactNode
  /**
   * The number shown in the tools bar for the zones being compared (« 3 »).
   * Undefined hides the button; clicking it calls `onCompare`.
   */
  comparedCount?: number
  onCompare?: () => void
  /** The section codes being compared, outlined on the map. Keep the array stable. */
  compared?: string[]
  /** A click on the map outside any pin while the « sélection » tool is on. */
  onMapClick?: (click: MapClick) => void
  /** A right click, or a long press on a touch screen, whatever the tool. */
  onMapInspect?: (click: MapClick) => void
}
