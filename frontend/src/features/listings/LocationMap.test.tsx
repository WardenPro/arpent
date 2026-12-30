import { render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { blank } from '../map/basemap'
import type { Near } from './location'
import LocationMap from './LocationMap'

const calls = vi.hoisted(() => ({
  options: [] as Record<string, unknown>[],
  controls: [] as unknown[],
  markers: [] as { el: HTMLElement; lngLat: [number, number]; on: boolean }[],
  boxes: [] as [number, number][][],
  fit: vi.fn(),
  setStyle: vi.fn(),
  removed: vi.fn(),
  handlers: {} as Record<string, () => void>,
  // A browser without WebGL2: MapLibre's constructor throws.
  broken: false,
}))

vi.mock('maplibre-gl', () => {
  class Map {
    constructor(opts: Record<string, unknown>) {
      if (calls.broken) throw new Error('WebGL2 is required to display this map')
      calls.options.push(opts)
    }
    addControl(control: unknown) {
      calls.controls.push(control)
    }
    on(event: string, fn: () => void) {
      calls.handlers[event] = fn
    }
    fitBounds = calls.fit
    setStyle = calls.setStyle
    remove = calls.removed
  }
  class Marker {
    entry: { el: HTMLElement; lngLat: [number, number]; on: boolean }
    constructor(opts: { element: HTMLElement }) {
      this.entry = { el: opts.element, lngLat: [0, 0], on: false }
      calls.markers.push(this.entry)
    }
    setLngLat(lngLat: [number, number]) {
      this.entry.lngLat = lngLat
      return this
    }
    addTo() {
      this.entry.on = true
      return this
    }
    remove() {
      this.entry.on = false
    }
  }
  class LngLatBounds {
    points: [number, number][]
    constructor(a: [number, number], b: [number, number]) {
      this.points = [a, b]
      calls.boxes.push(this.points)
    }
    extend(p: [number, number]) {
      this.points.push(p)
    }
  }
  class NavigationControl {
    constructor(public options: unknown) {}
  }
  return { Map, Marker, LngLatBounds, NavigationControl, setWorkerUrl() {} }
})

const station: Near = {
  kind: 'station',
  name: 'La Ciotat',
  lat: 43.2,
  lng: 5.63,
  levels: [],
  distance_m: 4100,
}
const school: Near = {
  kind: 'school',
  name: 'Jean Jaurès',
  lat: 43.171,
  lng: 5.601,
  levels: ['college'],
  public: false,
  distance_m: 137,
}

beforeEach(() => {
  calls.options = []
  calls.controls = []
  calls.markers = []
  calls.boxes = []
  calls.handlers = {}
  calls.broken = false
  vi.clearAllMocks()
})

describe('LocationMap', () => {
  it('says why in place of the map when MapLibre cannot start, and pins nothing', () => {
    calls.broken = true
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {})
    const stopped = vi.fn()
    render(
      <LocationMap lat={43.17} lng={5.6} places={[station]} interactive onUnavailable={stopped} />,
    )
    expect(stopped).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('status')).toHaveTextContent(
      "Cette carte demande WebGL2, que ce navigateur n'offre pas.",
    )
    expect(calls.markers).toEqual([])
    expect(calls.controls).toEqual([])
    expect(warn).toHaveBeenCalledWith('MapLibre ne démarre pas :', expect.any(Error))
    warn.mockRestore()
  })

  it('says why on its own too, with no page to tell', () => {
    calls.broken = true
    vi.spyOn(console, 'warn').mockImplementationOnce(() => {})
    render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    expect(screen.getByRole('status')).toHaveTextContent('WebGL2')
  })

  it('pins the ad, its station and its school, and frames them together', () => {
    const stopped = vi.fn()
    render(
      <LocationMap
        lat={43.17}
        lng={5.6}
        places={[station, school]}
        interactive={false}
        onUnavailable={stopped}
      />,
    )
    expect(stopped).not.toHaveBeenCalled()
    expect(calls.options).toHaveLength(1)
    expect(screen.queryByRole('status')).not.toBeInTheDocument() // the map started
    expect(calls.options[0]).toMatchObject({
      center: [5.6, 43.17],
      zoom: 15,
      interactive: false,
      attributionControl: { compact: true },
      style: expect.stringContaining('openfreemap'),
    })
    // A still picture: no zoom buttons under the button that opens it.
    expect(calls.controls).toEqual([])
    expect(calls.markers.map((m) => [m.el.textContent, m.el.title, m.lngLat, m.on])).toEqual([
      ['Gare', 'Gare : La Ciotat · 4,1 km', [5.63, 43.2], true],
      ['Collège', 'Jean Jaurès (collège), privé · 137 m', [5.601, 43.171], true],
      // The ad last: its pin is drawn over the others.
      ['Ce bien', 'Ce bien', [5.6, 43.17], true],
    ])
    expect(calls.markers[2]!.el.className).toBe(
      'rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap shadow bg-accent-strong text-white',
    )
    expect(calls.markers[0]!.el.className).toBe(
      'rounded-full px-2 py-0.5 text-xs font-medium whitespace-nowrap shadow border border-line bg-bg text-fg',
    )
    expect(calls.boxes).toEqual([
      [
        [5.6, 43.17],
        [5.6, 43.17],
        [5.63, 43.2],
        [5.601, 43.171],
      ],
    ])
    expect(calls.fit).toHaveBeenCalledWith(expect.anything(), {
      padding: 40,
      maxZoom: 15,
      animate: false,
    })
  })

  it('shows the ad alone, at street level, when nothing is known around it', () => {
    render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    expect(calls.markers.map((m) => m.el.textContent)).toEqual(['Ce bien'])
    expect(calls.fit).not.toHaveBeenCalled()
  })

  it('zooms and pans when opened large, without a compass', () => {
    render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive />)
    expect(calls.options[0]).toMatchObject({ interactive: true })
    expect(calls.controls).toEqual([expect.objectContaining({ options: { showCompass: false } })])
  })

  it('redraws its pins when the places arrive, on the same map', () => {
    const view = render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    const [first] = calls.markers
    view.rerender(<LocationMap lat={43.17} lng={5.6} places={[school]} interactive={false} />)
    expect(calls.options).toHaveLength(1)
    expect(first!.on).toBe(false)
    expect(calls.markers.filter((m) => m.on).map((m) => m.el.textContent)).toEqual([
      'Collège',
      'Ce bien',
    ])
  })

  it('falls back to a plain background when the basemap cannot be fetched, once', () => {
    render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    calls.handlers.error!()
    calls.handlers.error!()
    expect(calls.setStyle).toHaveBeenCalledTimes(1)
    expect(calls.setStyle).toHaveBeenCalledWith(blank(), { diff: false })
  })

  it('keeps the basemap when a tile fails after the style has loaded', () => {
    render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    calls.handlers['style.load']!()
    calls.handlers.error!()
    expect(calls.setStyle).not.toHaveBeenCalled()
  })

  it('removes the map and its pins with the page, and builds another for another ad', () => {
    const view = render(<LocationMap lat={43.17} lng={5.6} places={[]} interactive={false} />)
    view.rerender(<LocationMap lat={44} lng={5.6} places={[]} interactive={false} />)
    expect(calls.removed).toHaveBeenCalledTimes(1)
    expect(calls.options).toHaveLength(2)
    expect(calls.options[1]).toMatchObject({ center: [5.6, 44] })
    view.unmount()
    expect(calls.removed).toHaveBeenCalledTimes(2)
    expect(calls.markers.every((m) => !m.on)).toBe(true)
  })
})
