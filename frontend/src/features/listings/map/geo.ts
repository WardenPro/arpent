import type { Bbox } from '../../../api/map'

/** The box around the located ads (west, south, east, north); null when none is located. */
export function boundsOf(places: { lat?: number | null; lng?: number | null }[]): Bbox | null {
  let box: Bbox | null = null
  for (const { lat, lng } of places) {
    if (lat == null || lng == null) continue
    box = box
      ? [Math.min(box[0], lng), Math.min(box[1], lat), Math.max(box[2], lng), Math.max(box[3], lat)]
      : [lng, lat, lng, lat]
  }
  return box
}
