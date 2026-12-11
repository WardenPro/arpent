/**
 * Wider than 3° (map_communes.MAX_SPAN_DEG), the server sends the overview
 * instead of the communes. The margin absorbs the box's rounding and a few
 * pixels of padding.
 */
export const COMMUNE_SPAN_DEG = 2.5

/**
 * The least zoom at which a `width` × `height` px map centred on `lat` spans
 * at most `span` degrees each way: where the communes are drawn. MapLibre's
 * world is 512 px wide at zoom 0, and on screen a degree of latitude is
 * 1 / cos(lat) degrees of longitude (Mercator).
 */
export function communeZoom(
  width: number,
  height: number,
  lat: number,
  span = COMMUNE_SPAN_DEG,
): number {
  const px = Math.max(width, height * Math.cos((lat * Math.PI) / 180))
  return Math.log2((360 * px) / (512 * span))
}
