/**
 * The geometry of the full-screen photo (PhotoViewer), as pure functions.
 *
 * Lengths are CSS pixels and points are taken from the frame's centre. At
 * scale 1 the photo is whole and centred in its frame; a view moves the photo's
 * centre by `x`, `y` and enlarges it around that centre, which is what the CSS
 * `translate(x, y) scale(scale)` draws.
 */
export interface Point {
  x: number
  y: number
}
export interface Size {
  width: number
  height: number
}
export interface View extends Point {
  scale: number
}

export const MIN_SCALE = 1
export const MAX_SCALE = 5
/** The whole photo, centred. */
export const FIT: View = { scale: MIN_SCALE, x: 0, y: 0 }

const clamp = (value: number, min: number, max: number) => Math.min(max, Math.max(min, value))

/** The photo's size at scale 1: as large as the frame allows, whole (`object-contain`). */
export function fitted(natural: Size, frame: Size): Size {
  // Not loaded yet: its shape is unknown, the frame stands in for it.
  if (!natural.width || !natural.height) return frame
  const ratio = Math.min(frame.width / natural.width, frame.height / natural.height)
  return { width: natural.width * ratio, height: natural.height * ratio }
}

/**
 * The view, moved back so that the photo never leaves a gap it could fill:
 * a side longer than the frame covers it, a shorter one stays centred.
 */
export function bounded(view: View, photo: Size, frame: Size): View {
  const axis = (offset: number, photoSide: number, frameSide: number) => {
    const room = Math.max(0, (photoSide * view.scale - frameSide) / 2)
    // `0 - room` and not `-room`, which is -0 without room.
    return clamp(offset, 0 - room, room)
  }
  return {
    scale: view.scale,
    x: axis(view.x, photo.width, frame.width),
    y: axis(view.y, photo.height, frame.height),
  }
}

/**
 * The view at another scale (kept within bounds), the spot of the photo under
 * `from` ending up under `to`: the same point for a click or a wheel, the
 * middle of the two fingers before and after for a pinch.
 */
export function zoomAround(view: View, scale: number, from: Point, to: Point = from): View {
  const next = clamp(scale, MIN_SCALE, MAX_SCALE)
  const ratio = next / view.scale
  return {
    scale: next,
    x: to.x - (from.x - view.x) * ratio,
    y: to.y - (from.y - view.y) * ratio,
  }
}

/** Pixels in a wheel's line and page, for the browsers that count in those (`deltaMode` 1, 2). */
const WHEEL_UNIT_PX = [1, 16, 400]
const WHEEL_MAX_STEP = 0.3

/**
 * How much one wheel event enlarges the photo. Chrome and Firefox send a
 * trackpad's pinch as a wheel with Ctrl held, of about 100 × ln(scale) pixels:
 * a hundredth of it, and the photo grows as much as the fingers spread. The cap
 * keeps a mouse's real Ctrl + wheel, or one long flick, from jumping across the
 * whole range: ×1.35 a notch.
 */
export function wheelFactor(wheel: { deltaY: number; deltaMode: number; ctrlKey: boolean }) {
  const pixels = wheel.deltaY * (WHEEL_UNIT_PX[wheel.deltaMode] ?? 1)
  const step = pixels * (wheel.ctrlKey ? 0.01 : 0.002)
  return Math.exp(-clamp(step, -WHEEL_MAX_STEP, WHEEL_MAX_STEP))
}
