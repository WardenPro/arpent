import { render } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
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
  style: '',
}))
vi.mock('maplibre-gl', () => {
  class Map {
    constructor(opts: { style: string }) {
      calls.style = opts.style
    }
    addControl() {}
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

describe('ResultsMap', () => {
  it('pins each located result as a price pill that opens the ad', () => {
    localStorage.setItem('lbc.theme', 'light')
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
})
