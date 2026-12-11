import type { Bbox } from '../../api/map'
import { WORLD } from './franceOutline'

/** Web Mercator, MapLibre's projection, y down, on a world WORLD units wide: franceOutline's units. */
export function mercator(lon: number, lat: number): [number, number] {
  const phi = (lat * Math.PI) / 180
  return [
    ((lon + 180) / 360) * WORLD,
    ((1 - Math.log(Math.tan(Math.PI / 4 + phi / 2)) / Math.PI) / 2) * WORLD,
  ]
}

/**
 * The viewBox of a lon/lat box. Fitted with `meet`, it frames the box as
 * MapLibre's `bounds` does: centred, the box's longer side against the edges.
 */
export function viewBox([west, south, east, north]: Bbox): string {
  const [x0, y0] = mercator(west, north)
  const [x1, y1] = mercator(east, south)
  return `${x0} ${y0} ${x1 - x0} ${y1 - y0}`
}
