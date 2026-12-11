import { useEffect, useState } from 'react'
import type { Bbox } from '../../api/map'

/**
 * Least time between two boxes asked while a hand drags the map. A drag
 * moves it sixty times a second; a box of communes takes the server a few
 * hundred milliseconds.
 */
export const LIVE_MS = 250

export type View = { bbox: Bbox; zoom: number }

export type Pacer = {
  /** A box from the map: `live` while a hand still drags it, else where it came to rest. */
  move: (bbox: Bbox, zoom: number, live?: boolean) => void
  /** Whether the boxes already applied are still loading. */
  setBusy: (busy: boolean) => void
  stop: () => void
}

/**
 * Paces the boxes of a map for the requests they start. Where the map came
 * to rest is applied at once. While a hand drags it, the latest box goes
 * `interval` after the previous one, and not before that one has loaded: one
 * request in flight at a time, at the server's pace, each answer drawn before
 * the next box is asked — and a drag shorter than `interval` costs nothing
 * but the box it ends on.
 */
export function pacer(apply: (view: View) => void, interval = LIVE_MS): Pacer {
  let busy = false
  let pending: View | null = null
  let due = 0
  let timer: ReturnType<typeof setTimeout> | undefined

  const release = () => {
    if (busy || timer !== undefined || !pending) return
    const wait = due - Date.now()
    if (wait > 0) {
      timer = setTimeout(() => {
        timer = undefined
        release()
      }, wait)
      return
    }
    const view = pending
    pending = null
    apply(view)
  }

  return {
    move(bbox, zoom, live = false) {
      if (!live) {
        // A box still held back would land after this one: dropped.
        pending = null
        apply({ bbox, zoom })
        return
      }
      if (!pending) due = Date.now() + interval
      pending = { bbox, zoom }
      release()
    },
    setBusy(now) {
      busy = now
      release()
    },
    // A timer still set then finds nothing to apply.
    stop() {
      pending = null
    },
  }
}

/**
 * The map's `onMove`, paced (see `pacer`) for the queries that follow its box.
 * `apply` must not change between renders (a state setter); `busy`: whether
 * those queries are loading.
 */
export function useLiveMove(apply: (view: View) => void, busy: boolean): Pacer['move'] {
  const [pace] = useState(() => pacer(apply))
  useEffect(() => pace.setBusy(busy), [pace, busy])
  // Stryker disable next-line ArrayDeclaration: `pace` never changes (a state without setter), so [] runs the same
  useEffect(() => () => pace.stop(), [pace])
  return pace.move
}
