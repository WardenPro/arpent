import type { ReactNode } from 'react'
import type { Bbox, MapKind } from '../../../api/map'

/** The tools bar: « sélection » (pins, clicks) or the ruler. */
export type MapTool = 'select' | 'measure'

/** Where the reader clicked on the map, outside any pin, with the « sélection » tool. */
export interface MapClick {
  lng: number
  lat: number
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
  /** A click on the map outside any pin while the « sélection » tool is on. */
  onMapClick?: (click: MapClick) => void
}
