import { renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bbox } from '../../api/map'
import { LIVE_MS, pacer, useLiveMove } from './liveMove'

const box = (w: number): Bbox => [w, 48, w + 1, 49]
const at = (w: number, zoom = 11) => ({ bbox: box(w), zoom })

beforeEach(() => {
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
})

describe('pacer', () => {
  it('applies where the map came to rest at once', () => {
    const apply = vi.fn()
    pacer(apply).move(box(1), 12)
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(1, 12))
  })

  it('applies a drag shorter than the interval once, where it ends', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    p.move(box(1), 11, true)
    vi.advanceTimersByTime(LIVE_MS - 1)
    p.move(box(2), 11, true)
    expect(apply).not.toHaveBeenCalled()
    p.move(box(3), 11)
    // Nothing held back follows it.
    vi.advanceTimersByTime(10 * LIVE_MS)
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(3))
  })

  it('follows a long drag with its latest box, one per interval', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    // A second of drag, a frame every 16 ms.
    for (let t = 0; t < 1000; t += 16) {
      p.move(box(t), 11, true)
      vi.advanceTimersByTime(16)
    }
    expect(apply.mock.calls.map(([v]) => v.bbox[0])).toEqual([240, 496, 752])
    // One timer at a time, however many frames.
    expect(vi.getTimerCount()).toBe(1)
  })

  it('holds the next box while the previous one loads, then sends the latest', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    p.setBusy(true)
    p.move(box(1), 11, true)
    vi.advanceTimersByTime(LIVE_MS)
    p.move(box(2), 11, true)
    vi.advanceTimersByTime(10 * LIVE_MS)
    expect(apply).not.toHaveBeenCalled()
    // Loaded past its interval: the next box goes at once.
    p.setBusy(false)
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(2))
    // And only once: nothing is left to apply.
    p.setBusy(true)
    p.setBusy(false)
    vi.advanceTimersByTime(10 * LIVE_MS)
    expect(apply).toHaveBeenCalledOnce()
  })

  it('applies a box loaded right on its interval at once', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    p.setBusy(true)
    p.move(box(1), 11, true)
    vi.advanceTimersByTime(LIVE_MS)
    p.setBusy(false)
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(1))
  })

  it('still waits out the interval when the previous box loads quickly', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    p.move(box(1), 11, true)
    p.setBusy(false)
    expect(apply).not.toHaveBeenCalled()
    vi.advanceTimersByTime(LIVE_MS)
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(1))
  })

  it('applies nothing once stopped', () => {
    const apply = vi.fn()
    const p = pacer(apply)
    p.move(box(1), 11, true)
    p.stop()
    vi.advanceTimersByTime(10 * LIVE_MS)
    expect(apply).not.toHaveBeenCalled()
  })
})

describe('useLiveMove', () => {
  it('waits for the queries of the box applied, and stops with the page', () => {
    const apply = vi.fn()
    const hook = renderHook(({ busy }) => useLiveMove(apply, busy), {
      initialProps: { busy: true },
    })
    hook.result.current(box(1), 11, true)
    vi.advanceTimersByTime(LIVE_MS)
    expect(apply).not.toHaveBeenCalled()
    hook.rerender({ busy: false })
    expect(apply).toHaveBeenCalledExactlyOnceWith(at(1))

    hook.result.current(box(2), 11, true)
    hook.unmount()
    vi.advanceTimersByTime(10 * LIVE_MS)
    expect(apply).toHaveBeenCalledOnce()
  })

  it('keeps the same handler across renders', () => {
    const hook = renderHook(({ busy }) => useLiveMove(vi.fn(), busy), {
      initialProps: { busy: false },
    })
    const first = hook.result.current
    hook.rerender({ busy: true })
    expect(hook.result.current).toBe(first)
  })
})
