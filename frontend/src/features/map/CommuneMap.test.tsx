import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CommunesMap, MapListings } from '../../api/client'
import CommuneMap from './CommuneMap'
import { TILES_PATIENCE_MS } from './MapPlaceholder'

type Handler = (e?: unknown) => void

const fake = vi.hoisted(() => {
  const state = {
    handlers: {} as Record<string, Handler>,
    layers: new Set<string>(),
    sources: new Set<string>(['openmaptiles']),
    markers: [] as { el: HTMLElement; removed: boolean }[],
    calls: [] as [string, ...unknown[]][],
    styleLoaded: false,
  }
  class Map {
    constructor(opts: { style: unknown }) {
      state.calls.push(['new', opts.style])
    }
    addControl() {}
    on(event: string, layerOrFn: string | Handler, fn?: Handler) {
      state.handlers[fn ? `${event}:${layerOrFn as string}` : event] = fn ?? (layerOrFn as Handler)
    }
    getSource(id: string) {
      if (!state.sources.has(id)) return undefined
      return { setData: (d: unknown) => state.calls.push(['setData', d]) }
    }
    addSource(id: string) {
      state.sources.add(id)
    }
    getLayer(id: string) {
      return state.layers.has(id) ? { id } : undefined
    }
    addLayer(l: { id: string }) {
      state.layers.add(l.id)
    }
    removeLayer(id: string) {
      state.layers.delete(id)
    }
    setPaintProperty(...args: unknown[]) {
      state.calls.push(['paint', ...args])
    }
    setFilter(...args: unknown[]) {
      state.calls.push(['filter', ...args])
    }
    isStyleLoaded() {
      return state.styleLoaded
    }
    // Like MapLibre: a new style drops every layer and source of the old one.
    setStyle(style: unknown, opts: unknown) {
      state.calls.push(['setStyle', style, opts])
      state.layers.clear()
      state.sources = new Set(typeof style === 'string' ? ['openmaptiles'] : [])
    }
    easeTo(opts: unknown) {
      state.calls.push(['easeTo', opts])
    }
    fitBounds(b: unknown) {
      state.calls.push(['fitBounds', b])
    }
    queryRenderedFeatures() {
      return [{}, {}]
    }
    getZoom() {
      return 11
    }
    getBounds() {
      return { getWest: () => 6, getSouth: () => 48, getEast: () => 7, getNorth: () => 49 }
    }
    remove() {
      state.calls.push(['remove'])
    }
  }
  class Marker {
    entry: { el: HTMLElement; removed: boolean }
    constructor(opts: { element: HTMLElement }) {
      this.entry = { el: opts.element, removed: false }
      state.markers.push(this.entry)
    }
    setLngLat() {
      return this
    }
    addTo() {
      return this
    }
    remove() {
      this.entry.removed = true
    }
  }
  class NavigationControl {}
  class ScaleControl {}
  return { state, module: { Map, Marker, NavigationControl, ScaleControl, setWorkerUrl() {} } }
})
vi.mock('maplibre-gl', () => fake.module)

const commune = (code: string, ads: number) => ({
  code_commune: code,
  commune: `Ville ${code}`,
  sales: 10,
  median_ppsqm: 3000,
  lat: 48.5,
  lng: 6.5,
  ads,
})
const DATA: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [commune('a', 3), commune('b', 0), commune('c', 40)],
  breaks: [1000],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
}

const PINS: MapListings = {
  listings: [
    {
      id: 'ad/1',
      title: 'T3 lumineux',
      price: 185000,
      kind: 'for_sale',
      property_type: 'apartment',
      surface: 62,
      rooms: 3,
      city: 'Nancy',
      lat: 48.69,
      lng: 6.18,
    },
    { id: 'ad2', title: null, price: 750, kind: 'for_rent', lat: 48.691, lng: 6.181 },
  ],
  total: 2,
  truncated: false,
  too_wide: false,
}

const called = (name: string) => fake.state.calls.filter((c) => c[0] === name)

/** What the markers still on the map read, French number spacing made plain. */
const liveLabels = () =>
  fake.state.markers.filter((m) => !m.removed).map((m) => m.el.textContent?.replace(/\s/g, ' '))

/** A fresh fake map: no style yet, no layer, no marker. */
function reset() {
  fake.state.calls = []
  fake.state.layers.clear()
  fake.state.sources = new Set(['openmaptiles'])
  fake.state.markers = []
  fake.state.styleLoaded = false
}

/** Fires one of the fake map's listeners, as MapLibre would, inside React's act(). */
const fire = (event: string) =>
  act(() => {
    fake.state.handlers[event]?.()
  })

const renderMap = () =>
  render(
    <CommuneMap base="plan" focus={null} selected={null} onMove={vi.fn()} onSelect={vi.fn()} />,
  )

describe('CommuneMap', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('draws the communes, their bubbles and follows the controls', () => {
    const onMove = vi.fn()
    const onSelect = vi.fn()
    const props = { base: 'plan' as const, focus: null, selected: null, onMove, onSelect }
    const view = render(<CommuneMap {...props} />)
    expect(String(called('new')[0]?.[1])).toContain('openfreemap')

    // The style lands: our layers go in (no buildings outside 3D), data is painted.
    fire('style.load')
    expect([...fake.state.layers]).toEqual(['communes-fill', 'communes-selected'])
    fake.state.styleLoaded = true
    view.rerender(<CommuneMap {...props} data={DATA} selected="c" />)
    expect(called('setData').at(-1)?.[1]).toBe(DATA)
    expect(called('filter').at(-1)).toEqual([
      'filter',
      'communes-selected',
      ['==', ['get', 'code_commune'], 'c'],
    ])

    // Bubbles: only towns with ads, the busiest first, each one selectable.
    const live = fake.state.markers.filter((m) => !m.removed)
    expect(live.map((m) => m.el.textContent)).toEqual(['40', '3'])
    expect(live[0]?.el.getAttribute('aria-label')).toBe('Ville c : 40 annonces')
    live[1]?.el.click()
    expect(onSelect).toHaveBeenCalledWith('a')
    fake.state.handlers['click:communes-fill']?.({
      features: [{ properties: { code_commune: 'b' } }],
    })
    expect(onSelect).toHaveBeenLastCalledWith('b')
    fake.state.handlers['idle']?.()
    expect(view.getByTestId('commune-map').dataset.drawnCells).toBe('2')
    fake.state.handlers['moveend']?.()
    expect(onMove).toHaveBeenCalledWith([6, 48, 7, 49], 11)

    // Plan → 3D keeps the basemap; → satellite swaps it.
    view.rerender(<CommuneMap {...props} data={DATA} base="3d" />)
    expect(called('setStyle')).toHaveLength(0)
    expect(fake.state.layers.has('buildings-3d')).toBe(true)
    expect(called('easeTo').at(-1)?.[1]).toMatchObject({ pitch: 60 })
    view.rerender(<CommuneMap {...props} data={DATA} base="satellite" />)
    expect(called('setStyle')).toHaveLength(1)
    expect(JSON.stringify(called('setStyle')[0]?.[1])).toContain('arcgisonline')
    fire('style.load')
    expect([...fake.state.layers]).toEqual(['communes-fill', 'communes-selected'])
    expect(called('setData').at(-1)?.[1]).toBe(DATA)
    view.rerender(<CommuneMap {...props} data={DATA} base="plan" />)
    fire('style.load')
    expect(called('setStyle')).toHaveLength(2)
    expect(fake.state.layers.has('buildings-3d')).toBe(false)

    view.rerender(<CommuneMap {...props} data={DATA} focus={[1, 2, 3, 4]} />)
    expect(called('fitBounds').at(-1)?.[1]).toEqual([1, 2, 3, 4])
    view.unmount()
    expect(called('remove')).toHaveLength(1)
    expect(fake.state.markers.every((m) => m.removed)).toBe(true)
  })
  it('falls back to a blank style when the basemap never loads', () => {
    fake.state.calls = []
    fake.state.styleLoaded = false
    const props = { base: 'plan' as const, focus: null, selected: null }
    render(<CommuneMap {...props} onMove={vi.fn()} onSelect={vi.fn()} />)
    fake.state.handlers['error']?.()
    fake.state.handlers['error']?.()
    expect(called('setStyle')).toHaveLength(1)
    expect(JSON.stringify(called('setStyle')[0]?.[1])).toContain('background')
    // Once a style is up, a tile error is not ours to handle.
    fake.state.styleLoaded = true
    fake.state.handlers['error']?.()
    expect(called('setStyle')).toHaveLength(1)
  })

  it('paints the communes that arrive while a zoom is still loading tiles', () => {
    reset()
    const props = { base: 'plan' as const, focus: null, onMove: vi.fn(), onSelect: vi.fn() }
    const view = render(<CommuneMap {...props} selected={null} />)
    fire('style.load')
    // Mid-zoom, MapLibre's isStyleLoaded() is false until every tile of every
    // source is in: the new box's data must be drawn all the same.
    fake.state.styleLoaded = false
    view.rerender(<CommuneMap {...props} data={DATA} selected="c" />)
    expect(called('setData').at(-1)?.[1]).toBe(DATA)
    expect(called('paint').at(-1)?.[1]).toBe('communes-fill')
    expect(called('filter').at(-1)?.[2]).toEqual(['==', ['get', 'code_commune'], 'c'])
  })

  it('waits for the next style when a basemap swap has dropped the layers', () => {
    reset()
    const props = { focus: null, selected: null, onMove: vi.fn(), onSelect: vi.fn() }
    const view = render(<CommuneMap {...props} base="plan" />)
    fire('style.load')
    view.rerender(<CommuneMap {...props} base="satellite" />)
    // The swap is under way: no source to write to, and nothing thrown.
    const before = called('setData').length
    view.rerender(<CommuneMap {...props} base="satellite" data={DATA} />)
    expect(called('setData')).toHaveLength(before)
    // The new style lands with the latest data.
    fire('style.load')
    expect(called('setData').at(-1)?.[1]).toBe(DATA)
  })

  it('keeps a basemap that has loaded when a tile fails during a zoom', () => {
    reset()
    renderMap()
    fire('style.load')
    // Tiles still loading: isStyleLoaded() is false, but the style is up.
    fake.state.styleLoaded = false
    fire('error')
    expect(called('setStyle')).toHaveLength(0)
  })

  it('keeps the bubbles of the communes when the map is zoomed', () => {
    reset()
    const props = { base: 'plan' as const, focus: null, selected: null, onSelect: vi.fn() }
    const view = render(<CommuneMap {...props} onMove={vi.fn()} data={DATA} />)
    fire('style.load')
    fire('moveend')
    // The page keeps the previous box's data while the next one loads.
    view.rerender(<CommuneMap {...props} onMove={vi.fn()} data={DATA} />)
    expect(liveLabels()).toEqual(['40', '3'])
  })

  it('pins each ad once zoomed in to the street, and opens it', () => {
    reset()
    const onOpen = vi.fn()
    const props = { base: 'plan' as const, focus: null, selected: null, onSelect: vi.fn() }
    const view = render(<CommuneMap {...props} onMove={vi.fn()} onOpen={onOpen} data={DATA} />)
    fire('style.load')
    expect(liveLabels()).toEqual(['40', '3'])

    view.rerender(
      <CommuneMap {...props} onMove={vi.fn()} onOpen={onOpen} data={DATA} listings={PINS} />,
    )
    // The pins replace the commune bubbles, which would sit on top of them.
    const pins = fake.state.markers.filter((m) => !m.removed)
    expect(liveLabels()).toEqual(['185 000 €', '750 € /mois'])
    const first = pins[0]!.el
    expect(first.tagName).toBe('A')
    expect(first.getAttribute('href')).toBe('/annonces/ad%2F1')
    expect(first.getAttribute('aria-label')).toMatch(/^T3 lumineux — 185\s000 €$/)
    expect(pins[1]!.el.getAttribute('aria-label')).toBe('Annonce — 750 € /mois')
    first.click()
    expect(onOpen).toHaveBeenCalledWith('ad/1')
    // A modified click is the browser's: a new tab, not an in-app navigation.
    first.dispatchEvent(new MouseEvent('click', { bubbles: true, ctrlKey: true }))
    expect(onOpen).toHaveBeenCalledTimes(1)

    // Back out to the town: the bubbles return.
    view.rerender(<CommuneMap {...props} onMove={vi.fn()} onOpen={onOpen} data={DATA} />)
    expect(liveLabels()).toEqual(['40', '3'])
  })

  it('covers the map with the picture of France until its first complete draw', () => {
    renderMap()
    const picture = screen.getByRole('status', { name: 'Chargement de la carte' })
    // A style is not a map yet: its tiles are still on the way.
    fire('style.load')
    expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBe(picture)
    expect(picture).not.toHaveClass('invisible')
    fire('load')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    // It fades out over the map rather than vanishing.
    expect(picture).toHaveClass('invisible', 'opacity-0')
  })

  it('lifts the picture a while after the style, should the tiles never come', () => {
    vi.useFakeTimers()
    try {
      renderMap()
      // No style yet: nothing to show in its place, however long it takes.
      act(() => {
        vi.advanceTimersByTime(10 * TILES_PATIENCE_MS)
      })
      const picture = screen.getByRole('status', { name: 'Chargement de la carte' })
      fire('style.load')
      act(() => {
        vi.advanceTimersByTime(TILES_PATIENCE_MS - 1)
      })
      expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBe(picture)
      // A second style (the satellite) starts the wait over.
      fire('style.load')
      act(() => {
        vi.advanceTimersByTime(TILES_PATIENCE_MS - 1)
      })
      expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBe(picture)
      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(screen.queryByRole('status')).not.toBeInTheDocument()
      expect(picture).toHaveClass('invisible', 'opacity-0')
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves no wait behind once gone', () => {
    vi.useFakeTimers()
    try {
      const view = renderMap()
      fire('style.load')
      view.unmount()
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('says the map is unavailable offline, over the picture of France', () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    renderMap()
    expect(screen.getByRole('status')).toHaveTextContent('Carte indisponible hors connexion')
    expect(screen.getByRole('status').querySelector('svg[viewBox]')).not.toBeNull()
  })

  it('follows the browser going offline, and back online', () => {
    let online = true
    vi.spyOn(navigator, 'onLine', 'get').mockImplementation(() => online)
    renderMap()
    expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBeInTheDocument()

    online = false
    act(() => {
      window.dispatchEvent(new Event('offline'))
    })
    expect(screen.getByRole('status')).toHaveTextContent('Carte indisponible hors connexion')

    online = true
    act(() => {
      window.dispatchEvent(new Event('online'))
    })
    expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBeInTheDocument()
  })
})
