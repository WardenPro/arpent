import { useRef, type PointerEvent } from 'react'
import type { Bbox, LatLng } from '../../../api/map'

/**
 * Screen point → map coordinates, from the visible box alone (Web Mercator).
 *
 * A stopgap for the Carte page, whose map component is not ours to change:
 * exact while the map is flat and north-up (plan, satellite), approximate once
 * tilted or rotated. A map that owns its MapLibre instance should use
 * `map.unproject` instead.
 */
export function pointAt(
  bbox: Bbox,
  rect: { left: number; top: number; width: number; height: number },
  clientX: number,
  clientY: number,
): LatLng | null {
  if (rect.width <= 0 || rect.height <= 0) return null
  const [w, s, e, n] = bbox
  const fx = (clientX - rect.left) / rect.width
  const fy = (clientY - rect.top) / rect.height
  if (fx < 0 || fx > 1 || fy < 0 || fy > 1) return null
  const merc = (lat: number) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360))
  const unmerc = (y: number) => ((2 * Math.atan(Math.exp(y)) - Math.PI / 2) * 180) / Math.PI
  const yN = merc(n)
  const yS = merc(s)
  return { lat: unmerc(yN - fy * (yN - yS)), lng: w + fx * (e - w) }
}

const MOVE_TOLERANCE_PX = 10

/**
 * A touch held still for `ms` fires `onLongPress` with its screen position
 * and the box of the element that holds the handlers:
 * the phone's right click. A move (a pan) or a lift cancels it.
 */
export function useLongPress(onLongPress: (x: number, y: number, rect: DOMRect) => void, ms = 600) {
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const start = useRef({ x: 0, y: 0 })
  const cancel = () => {
    if (timer.current) clearTimeout(timer.current)
    timer.current = null
  }
  return {
    onPointerDown: (e: PointerEvent) => {
      if (e.pointerType !== 'touch') return
      cancel()
      const { clientX: x, clientY: y } = e
      const rect = e.currentTarget.getBoundingClientRect()
      start.current = { x, y }
      timer.current = setTimeout(() => {
        timer.current = null
        onLongPress(x, y, rect)
      }, ms)
    },
    onPointerMove: (e: PointerEvent) => {
      if (!timer.current) return
      const dx = e.clientX - start.current.x
      const dy = e.clientY - start.current.y
      if (Math.hypot(dx, dy) > MOVE_TOLERANCE_PX) cancel()
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
  }
}
