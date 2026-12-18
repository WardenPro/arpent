import { describe, expect, it, vi } from 'vitest'

const handlers: Record<string, () => void> = {}
const liftDark = vi.fn()

vi.mock('maplibre-gl', () => ({
  setWorkerUrl: vi.fn(),
  Map: class {
    on(event: string, fn: () => void) {
      handlers[event] = fn
    }
  },
}))
vi.mock('maplibre-gl/dist/maplibre-gl.css', () => ({}))
vi.mock('maplibre-gl/dist/maplibre-gl-worker.mjs?worker&url', () => ({ default: '' }))
vi.mock('../features/map/basemap', () => ({ liftDark }))

const { startMap } = await import('./maplibre')

describe('startMap', () => {
  it('makes the dark plan legible on every load of the style', () => {
    const map = startMap({} as never)
    expect(liftDark).not.toHaveBeenCalled()
    handlers['style.load']!()
    expect(liftDark).toHaveBeenCalledWith(map)
  })
})
