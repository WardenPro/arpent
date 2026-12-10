import { useRef, useState, type TouchEvent } from 'react'
import { narrowScreen } from '../lib/screen'

/** How far left a finger drags the drawer before letting go closes it. */
export const CLOSE_AT_PX = 64
/** Travel before a touch counts as a drag, and its direction is decided. */
const SLOP_PX = 8

/**
 * The phone drawer follows a finger dragged to the left, and closes when let
 * go far enough; short of that it springs back. A drag that starts vertical is
 * the list scrolling and is left alone, and so is every touch on a wide
 * screen, where the rail is not a drawer.
 */
export function useSwipeToClose(onClose: () => void) {
  const start = useRef<{ x: number; y: number } | null>(null)
  // Decided once per touch: true sideways, false vertical, null not yet.
  const sideways = useRef<boolean | null>(null)
  const [offset, setOffset] = useState(0)
  const latest = useRef(0)

  const move = (px: number) => {
    latest.current = px
    setOffset(px)
  }
  const reset = () => {
    start.current = null
    sideways.current = null
    move(0)
  }

  return {
    /** Pixels the drawer is dragged left by: 0 or less. */
    offset,
    handlers: {
      onTouchStart(e: TouchEvent) {
        const t = e.touches[0]
        if (!t || e.touches.length !== 1 || !narrowScreen()) return
        start.current = { x: t.clientX, y: t.clientY }
        sideways.current = null
      },
      onTouchMove(e: TouchEvent) {
        const s = start.current
        const t = e.touches[0]
        if (!s || !t) return
        const dx = t.clientX - s.x
        const dy = t.clientY - s.y
        if (sideways.current === null) {
          if (Math.abs(dx) < SLOP_PX && Math.abs(dy) < SLOP_PX) return
          sideways.current = Math.abs(dx) > Math.abs(dy)
        }
        if (sideways.current) move(Math.min(0, dx))
      },
      onTouchEnd() {
        const close = latest.current <= -CLOSE_AT_PX
        reset()
        if (close) onClose()
      },
      onTouchCancel: reset,
    },
  }
}
