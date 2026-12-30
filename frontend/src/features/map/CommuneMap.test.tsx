import { act, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { CommunesMap, MapListings } from '../../api/client'
import CommuneMap from './CommuneMap'
import { TILES_PATIENCE_MS } from './MapPlaceholder'
import { communeZoom } from './zoom'

type Handler = (e?: unknown) => void

const fake = vi.hoisted(() => {
  const state = {
    handlers: {} as Record<string, Handler>,
    layers: new Set<string>(),
    sources: new Set<string>(['openmaptiles']),
    markers: [] as { el: HTMLElement; removed: boolean; at?: unknown }[],
    calls: [] as [string, ...unknown[]][],
    styleLoaded: false,
    // What our sources and layers were added with, by id.
    specs: {} as Record<string, unknown>,
    // What cameraForBounds answers: the view that fits the box asked.
    camera: undefined as { center: [number, number]; zoom: number } | undefined,
    // A browser without WebGL2: MapLibre's constructor throws.
    broken: false,
    canvas: { title: '' },
  }
  class Map {
    constructor(opts: { style: unknown }) {
      if (state.broken) throw new Error('WebGL2 is required to display this map')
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
    addSource(id: string, spec: unknown) {
      state.sources.add(id)
      state.specs[id] = spec
    }
    getLayer(id: string) {
      return state.layers.has(id) ? { id } : undefined
    }
    addLayer(l: { id: string }) {
      state.layers.add(l.id)
      state.specs[l.id] = l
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
    fitBounds(b: unknown, opts: unknown) {
      state.calls.push(['fitBounds', b, opts])
    }
    flyTo(opts: unknown) {
      state.calls.push(['flyTo', opts])
    }
    cameraForBounds(b: unknown, opts: unknown) {
      state.calls.push(['cameraForBounds', b, opts])
      return state.camera
    }
    getCanvas() {
      return state.canvas
    }
    getContainer() {
      return { clientWidth: 1024, clientHeight: 512 }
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
    entry: { el: HTMLElement; removed: boolean; at?: unknown }
    constructor(opts: { element: HTMLElement }) {
      this.entry = { el: opts.element, removed: false }
      state.markers.push(this.entry)
    }
    setLngLat(at: unknown) {
      this.entry.at = at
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
  departments: [],
  breaks: [1000],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
  caveats: [],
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
  fake.state.specs = {}
  fake.state.styleLoaded = false
  fake.state.camera = undefined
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
    expect([...fake.state.layers]).toEqual([
      'communes-fill',
      'communes-selected',
      'departements-outline',
    ])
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
    expect(live[0]?.at).toEqual([6.5, 48.5])
    // Grows with the log of the count: 22 px plus 7 per power of ten.
    expect(live.map((m) => m.el.style.width)).toEqual(['33px', '25px'])
    expect(live[0]?.el.style.height).toBe('33px')
    live[1]?.el.click()
    expect(onSelect).toHaveBeenCalledWith('a')
    fake.state.handlers['click:communes-fill']?.({
      features: [{ properties: { code_commune: 'b' } }],
    })
    expect(onSelect).toHaveBeenLastCalledWith('b')
    fake.state.handlers['idle']?.()
    expect(view.getByTestId('commune-map').dataset.drawnCells).toBe('2')
    fake.state.handlers['moveend']?.()
    expect(onMove).toHaveBeenCalledWith([6, 48, 7, 49], 11, false)

    // Plan → 3D keeps the basemap; → satellite swaps it.
    view.rerender(<CommuneMap {...props} data={DATA} base="3d" />)
    expect(called('setStyle')).toHaveLength(0)
    expect(fake.state.layers.has('buildings-3d')).toBe(true)
    expect(called('easeTo').at(-1)?.[1]).toMatchObject({ pitch: 60 })
    view.rerender(<CommuneMap {...props} data={DATA} base="satellite" />)
    expect(called('setStyle')).toHaveLength(1)
    expect(JSON.stringify(called('setStyle')[0]?.[1])).toContain('arcgisonline')
    fire('style.load')
    expect([...fake.state.layers]).toEqual([
      'communes-fill',
      'communes-selected',
      'departements-outline',
    ])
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
  it('says the rents of the place pointed at, where estimates colour the map', () => {
    reset()
    const reference = { source: 'Carte des loyers', year: 2025, surface: 52, furnished: false }
    const [a, b] = DATA.communes
    const data: CommunesMap = {
      ...DATA,
      communes: [
        { ...a!, reference_ppsqm: 12.4, median_ppsqm: 15, rents: 3 },
        { ...b!, commune: null, reference_ppsqm: 9, median_ppsqm: null },
      ],
      departments: [
        {
          code: '54',
          nom: 'Meurthe-et-Moselle',
          sales: 0,
          ads: 2,
          lat: 48.7,
          lng: 6.2,
          reference_ppsqm: 11,
          bbox: [5, 48, 7, 49],
        },
      ],
      reference,
    }
    const props = { base: 'plan' as const, focus: null, selected: null }
    const shared = { ...props, onMove: vi.fn(), onSelect: vi.fn() }
    const view = render(<CommuneMap {...shared} />)
    const point = (properties?: Record<string, unknown>) => {
      fake.state.handlers['mousemove:communes-fill']?.({
        features: properties ? [{ properties }] : undefined,
      })
      return fake.state.canvas.title
    }
    expect(point({ code_commune: 'a' })).toBe('')
    view.rerender(<CommuneMap {...shared} data={data} />)
    expect(point({ code_commune: 'a' })).toBe(
      'Ville a : loyer estimé 12,4 €/m²/mois ; nos annonces 15 €/m²/mois · 3 loyers',
    )
    expect(point({ code_commune: 'b' })).toBe('b : loyer estimé 9 €/m²/mois')
    expect(point({ departement: '54' })).toBe('Meurthe-et-Moselle : loyer estimé 11 €/m²/mois')
    expect(point({ departement: '99' })).toBe('')
    point({ code_commune: 'a' })
    fake.state.handlers['mouseleave:communes-fill']?.()
    expect(fake.state.canvas.title).toBe('')
    point({ code_commune: 'a' })
    expect(point()).toBe('')
    point({ code_commune: 'a' })
    fake.state.handlers['mousemove:communes-fill']?.({ features: [] })
    expect(fake.state.canvas.title).toBe('')
    const titles = () => fake.state.markers.filter((m) => !m.removed).map((m) => m.el.title)
    expect(titles()).toEqual([
      'Ville a : loyer estimé 12,4 €/m²/mois ; nos annonces 15 €/m²/mois · 3 loyers',
    ])
    view.rerender(<CommuneMap {...shared} data={{ ...data, too_wide: true }} />)
    expect(titles()).toEqual([
      'Meurthe-et-Moselle : loyer estimé 11 €/m²/mois : cliquer pour zoomer',
    ])
    // The sales, and the rents of our ads alone, say what they always did.
    view.rerender(<CommuneMap {...shared} data={{ ...data, reference: null }} />)
    expect(point({ code_commune: 'a' })).toBe('')
    expect(titles()).toEqual([''])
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
    // A whole new style, not a patch of the one that never came.
    expect(called('setStyle')[0]?.[2]).toEqual({ diff: false })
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

  it('flies to the town searched in under a second: its ads are asked only on landing', () => {
    reset()
    const props = { base: 'plan' as const, selected: null, onSelect: vi.fn() }
    const onMove = vi.fn()
    const { rerender } = render(<CommuneMap {...props} focus={null} onMove={onMove} />)
    fire('style.load')
    onMove.mockClear()
    rerender(<CommuneMap {...props} focus={[6.17, 48.68, 6.19, 48.69]} onMove={onMove} />)
    // Without a duration, MapLibre takes the time the distance asks: seconds.
    expect(called('fitBounds')).toEqual([
      ['fitBounds', [6.17, 48.68, 6.19, 48.69], { padding: 40, maxZoom: 13, duration: 800 }],
    ])
    fire('move')
    expect(onMove).not.toHaveBeenCalled()
    fire('moveend')
    expect(onMove).toHaveBeenCalledExactlyOnceWith([6, 48, 7, 49], 11, false)
  })

  it('follows a drag all along, glide included, and a zoom only where it ends', () => {
    reset()
    const onMove = vi.fn()
    render(
      <CommuneMap base="plan" focus={null} selected={null} onMove={onMove} onSelect={vi.fn()} />,
    )
    fire('style.load')
    expect(onMove).toHaveBeenLastCalledWith([6, 48, 7, 49], 11, false)
    onMove.mockClear()
    // A zoom (wheel, buttons) or a flight: nothing on the way.
    fire('move')
    expect(onMove).not.toHaveBeenCalled()
    fire('dragstart')
    fire('move')
    fire('move')
    expect(onMove.mock.calls).toEqual([
      [[6, 48, 7, 49], 11, true],
      [[6, 48, 7, 49], 11, true],
    ])
    fire('moveend')
    expect(onMove).toHaveBeenLastCalledWith([6, 48, 7, 49], 11, false)
    // The drag is over: the next zoom is quiet again until it ends.
    onMove.mockClear()
    fire('move')
    expect(onMove).not.toHaveBeenCalled()
  })

  it('zoomed out past a region, outlines the départements, counts their ads, zooms into one', () => {
    reset()
    const onSelect = vi.fn()
    const dep = (code: string, nom: string, ads: number, lat: number, lng: number) => ({
      code,
      nom,
      ads,
      sales: 10,
      median_ppsqm: 3000,
      lat,
      lng,
      bbox: [lng - 0.5, lat - 0.5, lng + 0.5, lat + 0.5],
    })
    const overview: CommunesMap = {
      ...DATA,
      communes: [],
      too_wide: true,
      departments: [
        dep('13', 'Bouches-du-Rhône', 3, 43.3, 5.4),
        dep('48', 'Lozère', 0, 44.5, 3.5),
        dep('54', 'Meurthe-et-Moselle', 12, 48.7, 6.2),
      ],
    }
    const view = render(
      <CommuneMap base="plan" focus={null} selected={null} onMove={vi.fn()} onSelect={onSelect} />,
    )
    fire('style.load')
    // The départements' outlines: a line over the features that carry one,
    // their source crediting IGN and Etalab (Licence Ouverte).
    expect(fake.state.specs['departements-outline']).toEqual({
      id: 'departements-outline',
      type: 'line',
      source: 'communes',
      filter: ['has', 'departement'],
      paint: { 'line-color': '#ffffff', 'line-width': 1, 'line-opacity': 0.8 },
    })
    expect(fake.state.specs['communes']).toMatchObject({
      type: 'geojson',
      attribution: 'Départements © IGN, Etalab',
    })
    // A click before any data, or off any feature, moves nothing.
    fake.state.handlers['click:communes-fill']?.({})
    fake.state.handlers['click:communes-fill']?.({
      features: [{ properties: { departement: '54' } }],
    })
    expect(called('flyTo')).toHaveLength(0)
    view.rerender(
      <CommuneMap
        base="plan"
        focus={null}
        selected={null}
        onMove={vi.fn()}
        onSelect={onSelect}
        data={overview}
      />,
    )
    // A count inside each département that has ads, none for Lozère.
    const live = fake.state.markers.filter((m) => !m.removed)
    expect(live.map((m) => m.el.textContent)).toEqual(['3', '12'])
    expect(live.map((m) => m.at)).toEqual([
      [5.4, 43.3],
      [6.2, 48.7],
    ])
    const [marseille, nancy] = live.map((m) => m.el)
    expect(nancy?.getAttribute('aria-label')).toBe(
      'Meurthe-et-Moselle (54) : 12 annonces, zoomer dessus',
    )
    expect(nancy?.title).toBe('Meurthe-et-Moselle : cliquer pour zoomer')

    // Small enough for the communes' view: all of it on screen.
    const least = communeZoom(1024, 512, 48.7)
    fake.state.camera = { center: [6.1, 48.6], zoom: least }
    nancy?.click()
    expect(called('cameraForBounds').at(-1)).toEqual([
      'cameraForBounds',
      [5.7, 48.2, 6.7, 49.2],
      { padding: 40 },
    ])
    expect(called('flyTo').at(-1)?.[1]).toEqual({ center: [6.1, 48.6], zoom: least })

    // Wider than that view: as much of it as the communes allow, on its middle.
    fake.state.camera = { center: [5.3, 43.2], zoom: 5 }
    marseille?.click()
    expect(called('flyTo').at(-1)?.[1]).toEqual({
      center: [5.3, 43.2],
      zoom: communeZoom(1024, 512, 43.3),
    })
    fake.state.camera = undefined
    nancy?.click()
    expect(called('flyTo').at(-1)?.[1]).toEqual({ center: [6.2, 48.7], zoom: least })

    // A click on the département itself, ads or not, does the same.
    const flights = called('flyTo').length
    fake.state.camera = { center: [3.5, 44.5], zoom: 9 }
    fake.state.handlers['click:communes-fill']?.({
      features: [{ properties: { departement: '48', nom: 'Lozère' } }],
    })
    expect(called('flyTo').at(-1)?.[1]).toEqual({ center: [3.5, 44.5], zoom: 9 })
    // Outside any listed département, nothing moves; no commune is selected.
    fake.state.handlers['click:communes-fill']?.({ features: [{ properties: {} }] })
    fake.state.handlers['click:communes-fill']?.({ features: [] })
    expect(called('flyTo')).toHaveLength(flights + 1)
    expect(onSelect).not.toHaveBeenCalled()

    // Back to the communes: their bubbles replace the départements' counts.
    view.rerender(
      <CommuneMap
        base="plan"
        focus={null}
        selected={null}
        onMove={vi.fn()}
        onSelect={onSelect}
        data={DATA}
      />,
    )
    expect(liveLabels()).toEqual(['40', '3'])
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
    // Not prevented either (jsdom then tries to open the link, and says it cannot).
    const modified = new MouseEvent('click', { bubbles: true, cancelable: true, ctrlKey: true })
    expect(first.dispatchEvent(modified)).toBe(true)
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

  it('says why over the picture of France when MapLibre cannot start', () => {
    fake.state.broken = true
    fake.state.calls = []
    fake.state.markers = []
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const onUnavailable = vi.fn()
    try {
      render(
        <CommuneMap
          base="plan"
          focus={null}
          selected={null}
          onMove={vi.fn()}
          onSelect={vi.fn()}
          onUnavailable={onUnavailable}
        />,
      )
      expect(onUnavailable).toHaveBeenCalledOnce()
      expect(called('new')).toEqual([])
      expect(screen.getByRole('status')).toHaveTextContent(
        "Cette carte demande WebGL2, que ce navigateur n'offre pas.",
      )
      // The picture stays, no longer announcing a load that will never end.
      expect(document.querySelector('svg[viewBox]')).not.toBeNull()
      expect(screen.queryByLabelText('Chargement de la carte')).not.toBeInTheDocument()
      expect(fake.state.markers).toEqual([])
      // A page that does not listen for it gets the message all the same.
      renderMap()
      expect(screen.getAllByRole('status')).toHaveLength(2)
    } finally {
      fake.state.broken = false
    }
  })

  it('searches a town all the same without a map to fly over', () => {
    fake.state.broken = true
    fake.state.calls = []
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const props = { base: 'plan' as const, selected: null, onMove: vi.fn(), onSelect: vi.fn() }
    try {
      const { rerender } = render(<CommuneMap {...props} focus={null} />)
      rerender(<CommuneMap {...props} focus={[6.17, 48.68, 6.19, 48.69]} />)
      expect(called('fitBounds')).toEqual([])
      expect(screen.getByRole('status')).toHaveTextContent('Cette carte demande WebGL2')
    } finally {
      fake.state.broken = false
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
