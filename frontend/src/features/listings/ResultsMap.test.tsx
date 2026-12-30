import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { MapListing } from '../../api/client'
import { TILES_PATIENCE_MS } from '../map/MapPlaceholder'
import type { Choropleth } from './map/choropleth'
import ResultsMap, { type ResultsMapProps } from './ResultsMap'

const calls = vi.hoisted(() => ({
  options: null as null | Record<string, unknown>,
  controls: [] as [string, string][],
  markers: [] as { el: HTMLElement; lngLat: [number, number]; anchor: string }[],
  built: 0,
  fit: vi.fn(),
  removed: vi.fn(),
  setStyle: vi.fn(),
  easeTo: vi.fn(),
  paint: vi.fn(),
  layout: vi.fn(),
  filter: vi.fn(),
  // What `queryRenderedFeatures` finds under a point (a click); the idle count asks for none.
  under: [] as { properties?: Record<string, unknown> }[],
  handlers: {} as Record<string, (e?: unknown) => void>,
  sources: {} as Record<string, { setData: ReturnType<typeof vi.fn> }>,
  layers: new Set<string>(),
  zoom: 10,
  // Pixels per degree: zooming in spreads the pins apart.
  scale: 1000,
  camera: undefined as undefined | { zoom: number },
  // A browser without WebGL2: MapLibre's constructor throws.
  broken: false,
}))

vi.mock('maplibre-gl', () => {
  class Map {
    canvas = document.createElement('canvas')
    constructor(opts: Record<string, unknown>) {
      if (calls.broken) throw new Error('WebGL2 is required to display this map')
      calls.options = opts
      calls.built++
    }
    addControl(control: { name: string }, position: string) {
      calls.controls.push([control.name, position])
    }
    on(event: string, fn: (e?: unknown) => void) {
      calls.handlers[event] = fn
    }
    getBounds() {
      return { getWest: () => 6, getSouth: () => 48, getEast: () => 7, getNorth: () => 49 }
    }
    getZoom() {
      return calls.zoom
    }
    project([lng, lat]: [number, number]) {
      // The box shown is 6–7° east, 48–49° north: its top left corner is (0, 0).
      return { x: (lng - 6) * calls.scale, y: (49 - lat) * calls.scale }
    }
    cameraForBounds() {
      return calls.camera
    }
    getSource(id: string) {
      return calls.sources[id]
    }
    addSource(id: string) {
      calls.sources[id] = { setData: vi.fn() }
    }
    addLayer(layer: { id: string }) {
      calls.layers.add(layer.id)
    }
    getLayer(id: string) {
      return calls.layers.has(id) ? {} : undefined
    }
    queryRenderedFeatures(_where?: unknown, options?: unknown) {
      return options ? calls.under : [{}, {}, {}]
    }
    getCanvas() {
      return this.canvas
    }
    setPaintProperty = calls.paint
    setLayoutProperty = calls.layout
    setFilter = calls.filter
    setStyle = calls.setStyle
    easeTo = calls.easeTo
    fitBounds = calls.fit
    remove = calls.removed
  }
  class Marker {
    entry: { el: HTMLElement; lngLat: [number, number]; anchor: string }
    constructor(opts: { element: HTMLElement; anchor: string }) {
      this.entry = { el: opts.element, lngLat: [0, 0], anchor: opts.anchor }
    }
    setLngLat(lngLat: [number, number]) {
      this.entry.lngLat = lngLat
      return this
    }
    getElement() {
      return this.entry.el
    }
    // On the page, as MapLibre does: focusable, clickable.
    addTo() {
      calls.markers.push(this.entry)
      document.body.append(this.entry.el)
      return this
    }
    remove() {
      this.entry.el.remove()
      calls.markers = calls.markers.filter((m) => m !== this.entry)
    }
  }
  class LngLatBounds {
    extend() {}
  }
  class NavigationControl {
    name = 'navigation'
  }
  class GeolocateControl {
    name = 'geolocate'
  }
  return { Map, Marker, LngLatBounds, NavigationControl, GeolocateControl, setWorkerUrl() {} }
})

const fire = (event: string, e?: unknown) =>
  act(() => {
    calls.handlers[event]?.(e)
  })

const pin = (
  id: string,
  lng: number,
  lat: number,
  extra: Partial<MapListing> = {},
): MapListing => ({
  id,
  title: `Annonce ${id}`,
  price: 250_000,
  kind: 'for_sale',
  property_type: 'apartment',
  surface: 50,
  rooms: 2,
  city: 'Nancy',
  lat,
  lng,
  ...extra,
})

// 1 px = 0.001° at the default scale: a and b overlap, c stands apart.
const PINS = [
  pin('a', 6.0, 48.5, { price: 698_000 }),
  pin('b', 6.01, 48.5, { price: 120_000 }),
  pin('c', 6.5, 48.5, { price: 300_000, property_type: 'house', rooms: 5, surface: 91 }),
]

const PRICES: Choropleth = {
  source: 'commune',
  unit: ['commune', 'communes'],
  geojson: { type: 'FeatureCollection', features: [] },
  breaks: [2000, 2500, 3000, 3500, 4000],
  zone: { medianPpsqm: 2700, sales: 40, units: 3 },
  tooWide: false,
  truncated: false,
}

function setup(extra: Partial<ResultsMapProps> = {}) {
  const props: ResultsMapProps = {
    pins: PINS,
    layers: { prices: true, pins: true },
    base: 'plan',
    highlighted: null,
    selected: [],
    frame: null,
    tool: 'select',
    onMove: vi.fn(),
    onSelect: vi.fn(),
    onOpen: vi.fn(),
    onMapClick: vi.fn(),
    onMapInspect: vi.fn(),
    ...extra,
  }
  const utils = render(<ResultsMap {...props} />)
  const rerender = (more: Partial<ResultsMapProps>) => {
    Object.assign(props, more)
    utils.rerender(<ResultsMap {...props} />)
  }
  return { ...utils, props, rerender }
}

const markers = () => calls.markers.map((m) => m.el)
// French numbers: a narrow no-break space between thousands, read here as a plain one.
const plain = (text: string | null) => (text ?? '').replace(/\s/g, ' ')
const texts = () => markers().map((el) => plain(el.textContent))
const byLabel = (label: RegExp) =>
  markers().find((el) => label.test(plain(el.getAttribute('aria-label'))))!

describe('ResultsMap', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    calls.markers = []
    calls.controls = []
    calls.built = 0
    calls.handlers = {}
    calls.sources = {}
    calls.layers = new Set()
    calls.zoom = 10
    calls.scale = 1000
    calls.camera = undefined
    calls.under = []
    calls.broken = false
  })

  afterEach(() => {
    vi.restoreAllMocks()
    document.body.innerHTML = ''
  })

  it('says why over the picture of France when MapLibre cannot start, and pins nothing', () => {
    calls.broken = true
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    const onUnavailable = vi.fn()
    const { rerender } = setup({ onUnavailable })
    expect(onUnavailable).toHaveBeenCalledOnce()
    // The effects that follow the props find no map, and do nothing.
    rerender({ selected: ['a'], highlighted: 'a', base: 'satellite', tool: 'measure' })
    expect(calls.built).toBe(0)
    expect(markers()).toEqual([])
    expect(
      screen.getByText("Cette carte demande WebGL2, que ce navigateur n'offre pas."),
    ).toBeInTheDocument()
    expect(screen.queryByLabelText('Chargement de la carte')).not.toBeInTheDocument()
  })

  it('says why all the same to a page that does not listen for it', () => {
    calls.broken = true
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    setup()
    expect(
      screen.getByText("Cette carte demande WebGL2, que ce navigateur n'offre pas."),
    ).toBeInTheDocument()
  })

  it('pins every ad as a price pill, and groups the ones that overlap in a square', () => {
    setup()
    expect(markers()).toHaveLength(2)
    const group = markers().find((el) => el.dataset.kind === 'group')!
    expect(group).toHaveTextContent('2')
    expect(plain(group.getAttribute('aria-label'))).toBe(
      '2 annonces regroupées de 120 000 € à 698 000 €',
    )
    const single = markers().find((el) => el.dataset.kind === 'pin')!
    expect(single.tagName).toBe('BUTTON')
    expect(plain(single.textContent)).toBe('300 000 €')
    expect(plain(single.getAttribute('aria-label'))).toBe(
      'Maison à vendre, Nancy — 5 p. · 91 m² — 300 000 €',
    )
    // The pill points down at the ad; the group sits on its members' middle.
    expect(calls.markers.find((m) => m.el === single)).toMatchObject({
      anchor: 'bottom',
      lngLat: [6.5, 48.5],
    })
    expect(calls.markers.find((m) => m.el === group)?.lngLat[0]).toBeCloseTo(6.005)
    const map = screen.getByTestId('results-map')
    expect(map.dataset.pinned).toBe('3')
    expect(map.dataset.markers).toBe('2')
  })

  it('splits a group once zoomed in, and keeps every pin at every zoom', () => {
    const { props } = setup()
    fire('style.load')
    expect(props.onMove).toHaveBeenLastCalledWith([6, 48, 7, 49], 10)
    calls.scale = 100_000 // a few zoom levels closer: 10 px between a and b become 1 000
    calls.zoom = 16
    fire('moveend')
    expect(texts().sort()).toEqual(['120 000 €', '300 000 €', '698 000 €'])
    expect(props.onMove).toHaveBeenLastCalledWith([6, 48, 7, 49], 16)
    calls.scale = 10 // zoomed out to the country: one group of three
    calls.zoom = 6
    fire('moveend')
    expect(texts()).toEqual(['3'])
    expect(screen.getByTestId('results-map').dataset.pinned).toBe('3')
  })

  it('selects an ad on a first click, opens it on the second', async () => {
    const { props, rerender } = setup()
    const c = byLabel(/300 000/)
    expect(c.title).toMatch(/double clic.+ouvrir la fiche/)
    await userEvent.click(c)
    expect(props.onSelect).toHaveBeenCalledWith(['c'])
    expect(props.onOpen).not.toHaveBeenCalled()
    rerender({ selected: ['c'] })
    expect(byLabel(/300 000/)).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(byLabel(/300 000/))
    expect(props.onOpen).toHaveBeenCalledWith('c')
  })

  it('keeps a double click on a pin from zooming the map', () => {
    setup()
    const onMap = vi.fn()
    document.body.addEventListener('dblclick', onMap)
    byLabel(/300 000/).dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))
    expect(onMap).not.toHaveBeenCalled()
  })

  it('lets the keyboard reach the pins and act on them', async () => {
    const { props } = setup()
    const c = byLabel(/300 000/)
    c.focus()
    expect(c).toHaveFocus()
    // A pan that leaves the pin alone keeps its element, and the focus with it.
    fire('moveend')
    expect(byLabel(/300 000/)).toBe(c)
    expect(c).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(props.onSelect).toHaveBeenCalledWith(['c'])
    byLabel(/regroupées/).focus()
    calls.camera = { zoom: 14 }
    await userEvent.keyboard(' ')
    expect(calls.fit).toHaveBeenCalledOnce()
  })

  it('lights up the pin of the hovered row, or the group that holds it', () => {
    const { rerender } = setup()
    rerender({ highlighted: 'c' })
    expect(byLabel(/300 000/).dataset.on).toBe('true')
    expect(byLabel(/regroupées/).dataset.on).toBe('false')
    rerender({ highlighted: 'b' })
    expect(byLabel(/regroupées/).dataset.on).toBe('true')
    expect(byLabel(/regroupées/).style.zIndex).toBe('2')
    expect(byLabel(/300 000/).dataset.on).toBe('false')
    rerender({ highlighted: null, selected: ['c'] })
    expect(byLabel(/300 000/).dataset.on).toBe('true')
  })

  it('updates a group once per selection, however many ads it holds', () => {
    const { rerender } = setup()
    const group = byLabel(/regroupées/)
    expect(group).not.toHaveAttribute('aria-pressed')
    const changes = new MutationObserver(vi.fn())
    changes.observe(group, { attributeFilter: ['data-on'] })
    rerender({ selected: ['b'], highlighted: 'c' })
    expect(group.dataset.on).toBe('true')
    expect(group).not.toHaveAttribute('aria-pressed')
    expect(byLabel(/300 000/)).toHaveAttribute('aria-pressed', 'false')
    expect(changes.takeRecords()).toHaveLength(1)
    changes.disconnect()
  })

  it('zooms in on a group that a zoom can split, selects it otherwise', async () => {
    const { props } = setup()
    calls.camera = { zoom: 15 }
    await userEvent.click(byLabel(/regroupées/))
    expect(calls.fit).toHaveBeenCalledWith(expect.anything(), { padding: 80, maxZoom: 18 })
    expect(props.onSelect).not.toHaveBeenCalled()
    // Already as close as the group gets: its ads go to the list instead.
    calls.camera = { zoom: 10.2 }
    await userEvent.click(byLabel(/regroupées/))
    expect(props.onSelect).toHaveBeenCalledWith(['a', 'b'])
  })

  it('selects ads at one address straight away: no zoom would split them', async () => {
    const { props } = setup({ pins: [pin('x', 6, 48), pin('y', 6, 48), pin('z', 6, 48)] })
    calls.camera = { zoom: 18 }
    await userEvent.click(byLabel(/3 annonces/))
    expect(calls.fit).not.toHaveBeenCalled()
    expect(props.onSelect).toHaveBeenCalledWith(['x', 'y', 'z'])
  })

  it('follows new pins, and hides them with their layer', () => {
    const { rerender } = setup()
    rerender({ pins: [pin('d', 6.2, 48.2)] })
    expect(texts()).toEqual(['250 000 €'])
    rerender({ layers: { prices: true, pins: false } })
    expect(markers()).toEqual([])
    expect(calls.built).toBe(1)
  })

  it('paints the choropleth from its source, hidden or too wide', () => {
    const { rerender } = setup({ choropleth: PRICES })
    fire('style.load')
    expect(calls.layers).toContain('prices-fill')
    expect(calls.sources.prices?.setData).toHaveBeenLastCalledWith(PRICES.geojson)
    expect(calls.paint).toHaveBeenCalledWith('prices-fill', 'fill-color', expect.any(Array))
    rerender({ layers: { prices: false, pins: true } })
    expect(calls.layout).toHaveBeenCalledWith('prices-fill', 'visibility', 'none')
    rerender({ choropleth: { ...PRICES, tooWide: true }, layers: { prices: true, pins: true } })
    expect(calls.sources.prices?.setData).toHaveBeenLastCalledWith({
      type: 'FeatureCollection',
      features: [],
    })
    fire('idle')
    expect(screen.getByTestId('results-map').dataset.drawnCells).toBe('3')
  })

  it('paints sections with their own medians and outlines, the compared ones in bold', () => {
    const sections: Choropleth = { ...PRICES, source: 'section', unit: ['section', 'sections'] }
    const { rerender } = setup({ choropleth: PRICES, compared: ['54395000AB'] })
    fire('style.load')
    expect(calls.layers).toEqual(
      new Set(['prices-fill', 'prices-line', 'prices-compared', 'ruler-line', 'ruler-points']),
    )
    expect(calls.layout).toHaveBeenCalledWith('prices-line', 'visibility', 'none')
    // A commune switches to its cells from street level: the step on zoom.
    const fill = () => calls.paint.mock.calls.filter(([id]) => id === 'prices-fill').at(-1)?.[2]
    expect(fill()).toEqual(expect.arrayContaining([['zoom']]))
    expect(calls.filter).toHaveBeenLastCalledWith('prices-compared', [
      'in',
      ['get', 'code'],
      ['literal', ['54395000AB']],
    ])
    rerender({ choropleth: sections })
    expect(fill()?.[0]).toBe('case')
    expect(JSON.stringify(fill())).not.toContain('cell_value')
    expect(calls.layout).toHaveBeenCalledWith('prices-line', 'visibility', 'visible')
    expect(calls.layout).toHaveBeenLastCalledWith('prices-compared', 'visibility', 'visible')
    rerender({ compared: ['54395000AB', '54395000AC'] })
    expect(calls.filter).toHaveBeenLastCalledWith('prices-compared', [
      'in',
      ['get', 'code'],
      ['literal', ['54395000AB', '54395000AC']],
    ])
  })

  it('names the commune or the section under a click', () => {
    const at = { lngLat: { lng: 6.18, lat: 48.69 }, point: { x: 180, y: 310 } }
    const { props, rerender } = setup({ choropleth: PRICES })
    fire('style.load')
    calls.under = [{ properties: { code_commune: '54395', commune: 'Nancy', value: 2400 } }]
    fire('click', at)
    expect(props.onMapClick).toHaveBeenLastCalledWith({
      lng: 6.18,
      lat: 48.69,
      zoom: 10,
      zone: { source: 'commune', code: '54395', label: 'Nancy', value: 2400, estimated: false },
    })
    const rents = { reference_ppsqm: 12.4 }
    const reference = { source: 'Carte des loyers', year: 2025, surface: 52, furnished: false }
    rerender({ choropleth: { ...PRICES, reference, rents: new Map([['54395', rents]]) } })
    fire('click', at)
    expect(props.onMapClick).toHaveBeenLastCalledWith(
      expect.objectContaining({ zone: expect.objectContaining({ rents, estimated: true }) }),
    )
    rerender({ choropleth: { ...PRICES, source: 'section', unit: ['section', 'sections'] } })
    calls.under = [{ properties: { code: '54395000AB', label: 'Nancy · section AB', value: null } }]
    fire('click', at)
    expect(props.onMapClick).toHaveBeenLastCalledWith(
      expect.objectContaining({
        zone: { source: 'section', code: '54395000AB', label: 'Nancy · section AB', value: null },
      }),
    )
    // Nothing painted there, or the prices hidden: no zone.
    calls.under = []
    fire('click', at)
    expect(props.onMapClick).toHaveBeenLastCalledWith({ lng: 6.18, lat: 48.69, zoom: 10 })
    calls.under = [{ properties: { code: '54395000AB', label: 'Nancy · section AB', value: 2300 } }]
    rerender({ layers: { prices: false, pins: true } })
    fire('click', at)
    expect(props.onMapClick).toHaveBeenLastCalledWith({ lng: 6.18, lat: 48.69, zoom: 10 })
  })

  it('opens the inspector on a right click or a long press, whatever the tool', () => {
    vi.useFakeTimers()
    try {
      const { props } = setup({ tool: 'measure' })
      const preventDefault = vi.fn()
      fire('contextmenu', { lngLat: { lng: 6.1, lat: 48.6 }, originalEvent: { preventDefault } })
      expect(preventDefault).toHaveBeenCalled()
      expect(props.onMapInspect).toHaveBeenLastCalledWith({ lng: 6.1, lat: 48.6, zoom: 10 })

      const touch = (fingers: number, x = 100, y = 100) => ({
        lngLat: { lng: 6.2, lat: 48.7 },
        point: { x, y },
        originalEvent: { touches: { length: fingers } },
      })
      // Held still: opened once, and the contextmenu Android sends after it is not counted.
      fire('touchstart', touch(1))
      act(() => vi.advanceTimersByTime(600))
      expect(props.onMapInspect).toHaveBeenCalledTimes(2)
      expect(props.onMapInspect).toHaveBeenLastCalledWith({ lng: 6.2, lat: 48.7, zoom: 10 })
      fire('contextmenu', { lngLat: { lng: 6.2, lat: 48.7 }, originalEvent: { preventDefault } })
      expect(props.onMapInspect).toHaveBeenCalledTimes(2)
      // Lifted, dragged or pinched before the time: nothing.
      fire('touchstart', touch(1))
      fire('touchend')
      fire('touchstart', touch(1))
      fire('touchmove', touch(1, 130, 100))
      fire('touchstart', touch(2))
      act(() => vi.advanceTimersByTime(2000))
      expect(props.onMapInspect).toHaveBeenCalledTimes(2)
      // A small tremor is still a press.
      fire('touchstart', touch(1))
      fire('touchmove', touch(1, 104, 103))
      act(() => vi.advanceTimersByTime(600))
      expect(props.onMapInspect).toHaveBeenCalledTimes(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('holds the first box until the map has drawn France, flies to it, then frames at once', () => {
    const { rerender } = setup()
    rerender({ frame: [5, 47, 5.2, 47.2] })
    // A style is not a draw: France stays under its picture.
    fire('style.load')
    expect(calls.fit).not.toHaveBeenCalled()
    // A newer box takes the place of the one waiting.
    rerender({ frame: [6, 48, 6.2, 48.2] })
    expect(calls.fit).not.toHaveBeenCalled()
    fire('load')
    // jsdom lays nothing out: a short map, an even margin.
    expect(calls.fit).toHaveBeenCalledExactlyOnceWith([6, 48, 6.2, 48.2], {
      padding: 40,
      maxZoom: 15,
      duration: 800,
    })
    rerender({ highlighted: 'a' })
    expect(calls.fit).toHaveBeenCalledOnce()
    rerender({ frame: [5, 47, 5.2, 47.2] })
    expect(calls.fit).toHaveBeenLastCalledWith([5, 47, 5.2, 47.2], {
      padding: 40,
      maxZoom: 15,
      duration: 0,
    })
  })

  it('says, for the end-to-end tests, once the map has reached the search', () => {
    const { rerender } = setup()
    const map = screen.getByTestId('results-map')
    fire('load')
    fire('moveend')
    expect(map).toHaveAttribute('data-bbox', '6,48,7,49')
    // Moved, not framed: no box yet.
    expect(map).not.toHaveAttribute('data-framed')
    rerender({ frame: [6, 48, 6.2, 48.2] })
    fire('moveend')
    expect(map).toHaveAttribute('data-framed', 'true')
  })

  it('gives the zoom of a camera at rest, not the one pins arriving in flight see', () => {
    const { rerender } = setup()
    const map = screen.getByTestId('results-map')
    fire('load')
    fire('moveend')
    expect(map).toHaveAttribute('data-zoom', '10.0')
    // The camera on its way to 11, the pins of the box it left arrive.
    calls.zoom = 10.6
    rerender({ pins: PINS.slice(1) })
    expect(map).toHaveAttribute('data-zoom', '10.0')
    calls.zoom = 11
    fire('moveend')
    expect(map).toHaveAttribute('data-zoom', '11.0')
  })

  it('lets a move that ends once the map is gone go by', () => {
    const { unmount } = setup()
    fire('load')
    unmount()
    expect(() => fire('moveend')).not.toThrow()
  })

  it('flies to the first box after the wait for the tiles, should they never come', () => {
    vi.useFakeTimers()
    try {
      setup({ frame: [6, 48, 6.2, 48.2] })
      fire('style.load')
      act(() => {
        vi.advanceTimersByTime(TILES_PATIENCE_MS - 1)
      })
      expect(calls.fit).not.toHaveBeenCalled()
      act(() => {
        vi.advanceTimersByTime(1)
      })
      expect(calls.fit).toHaveBeenCalledExactlyOnceWith([6, 48, 6.2, 48.2], {
        padding: 40,
        maxZoom: 15,
        duration: 800,
      })
    } finally {
      vi.useRealTimers()
    }
  })

  it('jumps to the first box too when the reader asks for less motion', () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(prefers-reduced-motion: reduce)',
    }))
    setup({ frame: [6, 48, 6.2, 48.2] })
    fire('load')
    expect(calls.fit).toHaveBeenCalledExactlyOnceWith([6, 48, 6.2, 48.2], {
      padding: 40,
      maxZoom: 15,
      duration: 0,
    })
  })

  it('flies when the system asks for no less motion', () => {
    vi.stubGlobal('matchMedia', () => ({ matches: false }))
    setup({ frame: [6, 48, 6.2, 48.2] })
    fire('load')
    expect(calls.fit).toHaveBeenCalledWith(
      expect.anything(),
      expect.objectContaining({ duration: 800 }),
    )
  })

  it('lays out only the pins near the screen, and frames clear of the overlays', () => {
    const size = (name: 'clientWidth' | 'clientHeight', px: number) =>
      vi.spyOn(HTMLElement.prototype, name, 'get').mockReturnValue(px)
    size('clientWidth', 900)
    size('clientHeight', 800)
    const { rerender } = setup({
      pins: [...PINS, pin('east', 7.5, 48.5), pin('edge', 6.95, 48.5)],
    })
    // 7.5° E is 1 500 px right of a 900 px map: not drawn; 6.95° E is.
    expect(screen.getByTestId('results-map').dataset.pinned).toBe('4')
    expect(texts().filter((t) => t === '250 000 €')).toHaveLength(1) // edge, not east
    fire('load')
    rerender({ frame: [6, 48, 6.2, 48.2] })
    expect(calls.fit).toHaveBeenCalledWith([6, 48, 6.2, 48.2], {
      padding: { top: 160, bottom: 130, left: 60, right: 60 },
      maxZoom: 15,
      duration: 800,
    })
  })

  it('reports a click on the map, and drops the selection', () => {
    const { props, rerender } = setup()
    fire('click', { lngLat: { lng: 6.1, lat: 48.6 } })
    expect(props.onMapClick).toHaveBeenCalledWith({ lng: 6.1, lat: 48.6, zoom: 10 })
    expect(props.onSelect).not.toHaveBeenCalled()
    rerender({ selected: ['c'] })
    fire('click', { lngLat: { lng: 6.1, lat: 48.6 } })
    expect(props.onSelect).toHaveBeenCalledWith([])
  })

  it('measures distances with the ruler, and forgets them when put down', async () => {
    const { props, rerender } = setup({ tool: 'measure' })
    fire('style.load')
    fire('load')
    expect(screen.getByRole('status')).toHaveTextContent('Cliquez sur la carte pour mesurer')
    fire('click', { lngLat: { lng: 2.3522, lat: 48.8566 } })
    fire('click', { lngLat: { lng: 4.8357, lat: 45.764 } })
    expect(props.onMapClick).not.toHaveBeenCalled()
    expect(screen.getByRole('status')).toHaveTextContent(/Règle : 391,\d\s?km/)
    expect(calls.sources.ruler?.setData).toHaveBeenLastCalledWith(
      expect.objectContaining({ features: expect.arrayContaining([expect.anything()]) }),
    )
    expect(calls.sources.ruler?.setData.mock.lastCall?.[0].features).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: 'Effacer' }))
    expect(screen.getByRole('status')).toHaveTextContent('Règle : —')
    fire('click', { lngLat: { lng: 2.3522, lat: 48.8566 } })
    rerender({ tool: 'select' })
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(calls.sources.ruler?.setData.mock.lastCall?.[0].features).toEqual([])
    rerender({ tool: 'measure' })
    expect(screen.getByRole('status')).toHaveTextContent('Règle : —')
  })

  it('speaks French and puts zoom, compass and location top left', () => {
    setup()
    expect(calls.options?.locale).toMatchObject({
      'NavigationControl.ZoomIn': 'Zoomer',
      'GeolocateControl.FindMyLocation': 'Me localiser',
    })
    expect(calls.controls).toEqual([
      ['navigation', 'top-left'],
      ['geolocate', 'top-left'],
    ])
  })

  it('switches basemaps: satellite is a new style, 3D a tilt', () => {
    const { rerender } = setup()
    rerender({ base: 'satellite' })
    expect(calls.setStyle).toHaveBeenCalledWith(
      expect.objectContaining({ sources: expect.objectContaining({ esri: expect.anything() }) }),
      { diff: false },
    )
    rerender({ base: '3d' })
    expect(calls.setStyle).toHaveBeenCalledTimes(2)
    expect(calls.easeTo).toHaveBeenLastCalledWith({ pitch: 60, duration: 600 })
  })

  it('keeps the picture of France until the first complete draw, on a plain background if need be', () => {
    setup()
    const picture = screen.getByRole('status', { name: 'Chargement de la carte' })
    expect(picture.querySelector('svg[viewBox]')).not.toBeNull()
    fire('error')
    fire('error')
    expect(calls.setStyle).toHaveBeenCalledOnce()
    expect(calls.setStyle.mock.calls[0]?.[0]).toMatchObject({ layers: [{ type: 'background' }] })
    // A whole new style, not a patch of the one that never came.
    expect(calls.setStyle.mock.calls[0]?.[1]).toEqual({ diff: false })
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
      setup()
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
      const { unmount } = setup()
      fire('style.load')
      unmount()
      expect(vi.getTimerCount()).toBe(0)
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves a later error alone once a style is up', () => {
    setup()
    fire('style.load')
    fire('error')
    expect(calls.setStyle).not.toHaveBeenCalled()
  })

  it('says the map is unavailable offline, over the picture of France', () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    setup()
    expect(screen.getByRole('status')).toHaveTextContent('Carte indisponible hors connexion')
    expect(screen.getByRole('status').querySelector('svg[viewBox]')).not.toBeNull()
  })

  it('cleans up its map and markers on the way out', () => {
    const { unmount } = setup()
    unmount()
    expect(calls.removed).toHaveBeenCalled()
    expect(markers()).toEqual([])
  })

  it('« Gares et écoles »: a marker each, named, only when the layer is on', () => {
    const pois = [
      { kind: 'station' as const, name: 'Nancy-Ville', lat: 48.69, lng: 6.17, levels: [] },
      {
        kind: 'school' as const,
        name: 'Collège Callot',
        lat: 48.7,
        lng: 6.18,
        levels: ['college' as const],
        public: true,
      },
    ]
    const { rerender, unmount } = setup({ pins: [], pois })
    expect(markers().filter((el) => el.dataset.kind === 'station')).toEqual([])
    rerender({ layers: { prices: true, pins: true, pois: true } })
    const station = markers().find((el) => el.dataset.kind === 'station')!
    expect(station).toHaveAttribute('aria-label', 'Gare : Nancy-Ville')
    expect(station).toHaveTextContent('G')
    const school = markers().find((el) => el.dataset.kind === 'school')!
    expect(school).toHaveAttribute('title', 'Collège Callot (collège)')
    expect(school).toHaveTextContent('C')
    rerender({ layers: { prices: true, pins: true, pois: false } })
    expect(markers().filter((el) => el.dataset.kind === 'school')).toEqual([])
    rerender({ layers: { prices: true, pins: true, pois: true } })
    unmount()
    expect(markers()).toEqual([])
  })
})
