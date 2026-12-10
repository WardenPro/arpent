import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { makeCard } from '../../test/utils'
import ResultsMap from './ResultsMap'

const navigate = vi.fn()
vi.mock('react-router', async (orig) => ({
  ...(await orig<object>()),
  useNavigate: () => navigate,
}))

const calls = vi.hoisted(() => ({
  markers: [] as HTMLElement[],
  fit: vi.fn(),
  removed: vi.fn(),
  setStyle: vi.fn(),
  handlers: {} as Record<string, () => void>,
  styleLoaded: false,
  style: '',
}))
vi.mock('maplibre-gl', () => {
  class Map {
    constructor(opts: { style: string }) {
      calls.style = opts.style
    }
    addControl() {}
    on(event: string, fn: () => void) {
      calls.handlers[event] = fn
    }
    isStyleLoaded() {
      return calls.styleLoaded
    }
    setStyle = calls.setStyle
    fitBounds = calls.fit
    remove = calls.removed
  }
  class Marker {
    constructor(opts: { element: HTMLElement }) {
      calls.markers.push(opts.element)
    }
    setLngLat() {
      return this
    }
    addTo() {
      return this
    }
    remove() {}
  }
  class LngLatBounds {
    extend() {}
  }
  class NavigationControl {}
  return { Map, Marker, LngLatBounds, NavigationControl, setWorkerUrl() {} }
})

/** Fires one of the fake map's listeners, as MapLibre would, inside React's act(). */
const fire = (event: string) =>
  act(() => {
    calls.handlers[event]?.()
  })

const renderMap = (listings = [makeCard('a')]) =>
  render(
    <MemoryRouter>
      <ResultsMap listings={listings} />
    </MemoryRouter>,
  )

describe('ResultsMap', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    calls.markers.length = 0
    calls.handlers = {}
    calls.styleLoaded = false
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('pins each located result as a price pill that opens the ad', () => {
    localStorage.setItem('arpent.theme', 'light')
    const { unmount } = render(
      <MemoryRouter>
        <ResultsMap
          listings={[
            makeCard('a'),
            makeCard('b', { lat: null }),
            makeCard('c', { kind: 'for_rent', price: 900 }),
          ]}
        />
      </MemoryRouter>,
    )
    expect(calls.style).toContain('liberty')
    expect(calls.markers).toHaveLength(2)
    expect(calls.fit).toHaveBeenCalledOnce()
    expect(calls.markers[1]?.textContent).toMatch(/900 € \/mois/)
    calls.markers[0]?.click()
    expect(navigate).toHaveBeenCalledWith('/annonces/a')
    unmount()
    expect(calls.removed).toHaveBeenCalled()
  })

  it('keeps a skeleton over the map until its style has loaded', () => {
    renderMap()
    expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBeInTheDocument()
    fire('style.load')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('shows the skeleton again when new listings rebuild the map', () => {
    const { rerender } = renderMap([makeCard('a')])
    fire('style.load')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()

    rerender(
      <MemoryRouter>
        <ResultsMap listings={[makeCard('b')]} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('status', { name: 'Chargement de la carte' })).toBeInTheDocument()
    fire('load')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('draws its pins on a plain background when the basemap never loads', () => {
    renderMap()
    fire('error')
    fire('error')
    expect(calls.setStyle).toHaveBeenCalledOnce()
    const [style, options] = calls.setStyle.mock.calls[0] ?? []
    expect(style).toMatchObject({ layers: [{ type: 'background' }] })
    expect(options).toEqual({ diff: false })
  })

  it('leaves a later error alone once a style is up', () => {
    calls.styleLoaded = true
    renderMap()
    fire('error')
    expect(calls.setStyle).not.toHaveBeenCalled()
  })

  it('says the map is unavailable offline, and does not pulse', () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    renderMap()
    expect(screen.getByRole('status')).toHaveTextContent('Carte indisponible hors connexion')
    expect(screen.getByRole('status')).not.toHaveClass('animate-pulse')
  })

  it('notes the lost link over a map that has drawn, without covering it', () => {
    renderMap()
    fire('style.load')
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    act(() => {
      window.dispatchEvent(new Event('offline'))
    })
    expect(screen.getByRole('status')).toHaveTextContent(
      'Hors connexion : la carte ne se met plus à jour',
    )
  })
})
