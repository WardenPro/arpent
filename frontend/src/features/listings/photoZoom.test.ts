import { describe, expect, it } from 'vitest'
import { bounded, FIT, fitted, wheelFactor, zoomAround, type Point, type View } from './photoZoom'

const frame = { width: 1000, height: 800 }

describe('fitted', () => {
  it('makes the photo as large as the frame allows, whole', () => {
    expect(fitted({ width: 2000, height: 1000 }, frame)).toEqual({ width: 1000, height: 500 })
    expect(fitted({ width: 100, height: 200 }, frame)).toEqual({ width: 400, height: 800 })
  })

  it('takes the frame’s own size while the photo’s is unknown', () => {
    expect(fitted({ width: 0, height: 0 }, frame)).toEqual(frame)
    expect(fitted({ width: 10, height: 0 }, frame)).toEqual(frame)
  })
})

describe('bounded', () => {
  const photo = { width: 1000, height: 500 }

  it('centres a photo that is not enlarged', () => {
    expect(bounded({ scale: 1, x: 40, y: -40 }, photo, frame)).toEqual(FIT)
  })

  it('stops the photo at its edges, on each side', () => {
    // 2000 × 1000 in 1000 × 800: 500 to spare each way across, 100 up and down.
    expect(bounded({ scale: 2, x: 900, y: 900 }, photo, frame)).toEqual({
      scale: 2,
      x: 500,
      y: 100,
    })
    expect(bounded({ scale: 2, x: -900, y: -900 }, photo, frame)).toEqual({
      scale: 2,
      x: -500,
      y: -100,
    })
    expect(bounded({ scale: 2, x: 120, y: -30 }, photo, frame)).toEqual({
      scale: 2,
      x: 120,
      y: -30,
    })
  })

  it('keeps centred the side that still fits, while the other one moves', () => {
    expect(bounded({ scale: 1.5, x: 100, y: 100 }, photo, frame)).toEqual({
      scale: 1.5,
      x: 100,
      y: 0,
    })
  })
})

describe('zoomAround', () => {
  /** The spot of the photo, at scale 1, that a view shows at a point. */
  const spot = (view: View, at: Point) => ({
    x: (at.x - view.x) / view.scale,
    y: (at.y - view.y) / view.scale,
  })

  it('keeps the spot under the pointer in place', () => {
    expect(zoomAround(FIT, 2, { x: 100, y: -50 })).toEqual({ scale: 2, x: -100, y: 50 })
    const start = { scale: 2, x: 30, y: -70 }
    const at = { x: 210, y: 90 }
    const after = zoomAround(start, 3, at)
    expect(after.scale).toBe(3)
    expect(spot(after, at).x).toBeCloseTo(spot(start, at).x)
    expect(spot(after, at).y).toBeCloseTo(spot(start, at).y)
  })

  it('brings the spot along when the fingers move', () => {
    const start = { scale: 1.5, x: 10, y: 20 }
    const from = { x: 50, y: 60 }
    const to = { x: -20, y: 90 }
    const after = zoomAround(start, 3, from, to)
    expect(spot(after, to).x).toBeCloseTo(spot(start, from).x)
    expect(spot(after, to).y).toBeCloseTo(spot(start, from).y)
  })

  it('stays between 1 and 5, the spot still in place at the limit', () => {
    expect(zoomAround(FIT, 0.2, { x: 0, y: 0 }).scale).toBe(1)
    expect(zoomAround(FIT, 12, { x: 100, y: 10 })).toEqual({ scale: 5, x: -400, y: -40 })
  })
})

describe('wheelFactor', () => {
  const wheel = (deltaY: number, deltaMode = 0, ctrlKey = false) =>
    wheelFactor({ deltaY, deltaMode, ctrlKey })

  it('enlarges on the way up and shrinks back by as much on the way down', () => {
    expect(wheel(-100)).toBeCloseTo(Math.exp(0.2))
    expect(wheel(-100) * wheel(100)).toBeCloseTo(1)
    expect(wheel(0)).toBe(1)
  })

  it('counts lines and pages as well as pixels', () => {
    expect(wheel(-3, 1)).toBeCloseTo(wheel(-48))
    expect(wheel(-0.1, 2)).toBeCloseTo(wheel(-40))
    expect(wheel(-40, 9)).toBeCloseTo(wheel(-40))
  })

  it('doubles the photo when a trackpad’s pinch doubles, over many small events', () => {
    const steps = 20
    const each = wheel((-100 * Math.log(2)) / steps, 0, true)
    expect(each ** steps).toBeCloseTo(2)
  })

  it('follows a trackpad’s pinch closely, and caps one long step', () => {
    expect(wheel(-10, 0, true)).toBeCloseTo(Math.exp(0.1))
    expect(wheel(-5000)).toBeCloseTo(Math.exp(0.3))
    expect(wheel(120, 0, true)).toBeCloseTo(Math.exp(-0.3))
  })
})
