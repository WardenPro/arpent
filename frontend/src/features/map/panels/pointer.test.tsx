import { fireEvent, render } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Bbox } from '../../../api/map'
import { pointAt, useLongPress } from './pointer'

const BOX: Bbox = [-1, 44, 1, 46]
const RECT = { left: 100, top: 50, width: 200, height: 400 }

describe('pointAt', () => {
  it('maps the corners and the middle (Web Mercator, so not the mean latitude)', () => {
    const top = pointAt(BOX, RECT, 100, 50)!
    expect(top.lat).toBeCloseTo(46, 9)
    expect(top.lng).toBe(-1)
    const corner = pointAt(BOX, RECT, 300, 450)!
    expect(corner.lat).toBeCloseTo(44, 9)
    expect(corner.lng).toBeCloseTo(1, 9)
    const mid = pointAt(BOX, RECT, 200, 250)!
    expect(mid.lng).toBeCloseTo(0, 9)
    expect(mid.lat).toBeGreaterThan(45) // north of the arithmetic middle
    expect(mid.lat).toBeLessThan(45.02)
  })

  it('refuses a point outside the map or an empty box', () => {
    expect(pointAt(BOX, RECT, 99, 60)).toBeNull()
    expect(pointAt(BOX, RECT, 150, 451)).toBeNull()
    expect(pointAt(BOX, { left: 0, top: 0, width: 0, height: 0 }, 0, 0)).toBeNull()
  })
})

function Pad({ onLong }: { onLong: (x: number, y: number, r: DOMRect) => void }) {
  return <div data-testid="pad" {...useLongPress(onLong, 500)} />
}

describe('useLongPress', () => {
  beforeEach(() => vi.useFakeTimers())
  afterEach(() => vi.useRealTimers())

  it('fires after a still touch, with the position and the box', () => {
    const onLong = vi.fn()
    const { getByTestId } = render(<Pad onLong={onLong} />)
    const pad = getByTestId('pad')
    fireEvent.pointerDown(pad, { pointerType: 'touch', clientX: 10, clientY: 20 })
    fireEvent.pointerMove(pad, { pointerType: 'touch', clientX: 14, clientY: 23 })
    vi.advanceTimersByTime(499)
    expect(onLong).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(onLong).toHaveBeenCalledWith(10, 20, expect.objectContaining({ width: 0 }))
  })

  it('a pan, a lift, a cancel or a mouse never fire', () => {
    const onLong = vi.fn()
    const { getByTestId } = render(<Pad onLong={onLong} />)
    const pad = getByTestId('pad')
    fireEvent.pointerDown(pad, { pointerType: 'touch', clientX: 0, clientY: 0 })
    fireEvent.pointerMove(pad, { pointerType: 'touch', clientX: 30, clientY: 0 })
    vi.advanceTimersByTime(600)
    fireEvent.pointerDown(pad, { pointerType: 'touch', clientX: 0, clientY: 0 })
    fireEvent.pointerUp(pad)
    vi.advanceTimersByTime(600)
    fireEvent.pointerDown(pad, { pointerType: 'touch', clientX: 0, clientY: 0 })
    fireEvent.pointerCancel(pad)
    vi.advanceTimersByTime(600)
    fireEvent.pointerDown(pad, { pointerType: 'mouse', clientX: 0, clientY: 0 })
    fireEvent.pointerMove(pad, { pointerType: 'mouse', clientX: 1, clientY: 0 })
    vi.advanceTimersByTime(600)
    expect(onLong).not.toHaveBeenCalled()
  })
})
