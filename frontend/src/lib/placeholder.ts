/**
 * The colours of the stand-in photos (`components/PlaceholderPhoto.tsx`), in the
 * look of the demo world's (`e2e/demo_world.py`): a vertical gradient from a
 * colour derived from a seed down to a dark floor.
 */

const FLOOR = 'rgb(40, 40, 48)'

/** FNV-1a, 32 bits: the same seed gives the same number in every render and browser. */
function hash32(seed: string): number {
  let h = 0x811c9dc5
  for (let i = 0; i < seed.length; i++) {
    h ^= seed.charCodeAt(i)
    h = Math.imul(h, 0x01000193)
  }
  return h >>> 0
}

/** One byte of the hash, remapped to 60-255 so no channel is too dark for the dark theme. */
function channel(h: number, shift: number): number {
  return 60 + Math.floor((((h >>> shift) & 0xff) / 255) * 195)
}

/** A stable `rgb(r, g, b)` for `seed`, every channel between 60 and 255. */
export function placeholderColor(seed: string): string {
  const h = hash32(seed)
  return `rgb(${channel(h, 16)}, ${channel(h, 8)}, ${channel(h, 0)})`
}

/** The seed's colour at the top, fading to the dark floor at the bottom. */
export function placeholderBackground(seed: string): string {
  return `linear-gradient(to bottom, ${placeholderColor(seed)}, ${FLOOR})`
}
