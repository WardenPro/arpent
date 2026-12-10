import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { Map as MapLibreMap } from 'maplibre-gl'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { SectionsMap } from '../../api/map'
import { sent, stubApi } from '../../test/utils'
import { MISSING, PALETTE } from './palette'
import {
  SECTIONS_FILL,
  SECTIONS_LINE,
  SECTIONS_SELECTED,
  SECTIONS_SOURCE,
  addSectionsLayer,
  removeSectionsLayer,
  sectionFill,
  setSectionsData,
  useSections,
} from './sections'

const DATA: SectionsMap = {
  type: 'FeatureCollection',
  features: [{ type: 'Feature', id: '33063000HT', geometry: null, properties: { value: 4500 } }],
  breaks: [3000, 4000, 5000],
  kind: 'all',
  too_wide: false,
  truncated: false,
  available: true,
  value_kind: 'section_median',
}

/** Just enough of a MapLibre map to record what the layer helpers do to it. */
function fakeMap() {
  const sources = new Map<string, { setData: ReturnType<typeof vi.fn> }>()
  const layers = new Map<string, { spec: unknown; before?: string }>()
  const map = {
    getSource: (id: string) => sources.get(id),
    addSource: vi.fn((id: string) => sources.set(id, { setData: vi.fn() })),
    removeSource: vi.fn((id: string) => sources.delete(id)),
    getLayer: (id: string) => layers.get(id),
    addLayer: vi.fn((spec: { id: string }, before?: string) =>
      layers.set(spec.id, { spec, before }),
    ),
    removeLayer: vi.fn((id: string) => layers.delete(id)),
    setPaintProperty: vi.fn(),
    setFilter: vi.fn(),
  }
  return { map: map as unknown as MapLibreMap, raw: map, sources, layers }
}

describe('sections layer', () => {
  it('colours by quantile class, grey without a median', () => {
    expect(sectionFill([])).toEqual(['case', ['==', ['get', 'value'], null], MISSING, PALETTE[0]])
    const fill = sectionFill([3000, 4000]) as unknown[]
    expect(fill[3]).toEqual([
      'step',
      ['to-number', ['get', 'value']],
      PALETTE[0],
      3000,
      PALETTE[1],
      4000,
      PALETTE[2],
    ])
  })

  it('adds its source and layers once, under a given layer', () => {
    const { map, raw, layers } = fakeMap()
    addSectionsLayer(map, { beforeId: 'labels', opacity: 0.5, minzoom: 11 })
    addSectionsLayer(map)
    expect(raw.addSource).toHaveBeenCalledTimes(1)
    expect(raw.addSource).toHaveBeenCalledWith(
      SECTIONS_SOURCE,
      expect.objectContaining({
        type: 'geojson',
        promoteId: 'code',
      }),
    )
    expect([...layers.keys()]).toEqual([SECTIONS_FILL, SECTIONS_LINE, SECTIONS_SELECTED])
    expect(layers.get(SECTIONS_FILL)).toMatchObject({
      before: 'labels',
      spec: { minzoom: 11, paint: { 'fill-opacity': 0.5 } },
    })
  })

  it('repaints with new data and outlines the selected section', () => {
    const { map, raw, sources } = fakeMap()
    setSectionsData(map, DATA, '33063000HT') // before the layer exists: a no-op
    expect(raw.setPaintProperty).not.toHaveBeenCalled()
    addSectionsLayer(map)
    setSectionsData(map, DATA, '33063000HT')
    expect(sources.get(SECTIONS_SOURCE)!.setData).toHaveBeenCalledWith(DATA)
    expect(raw.setPaintProperty).toHaveBeenCalledWith(
      SECTIONS_FILL,
      'fill-color',
      sectionFill(DATA.breaks),
    )
    expect(raw.setFilter).toHaveBeenCalledWith(SECTIONS_SELECTED, [
      '==',
      ['get', 'code'],
      '33063000HT',
    ])
    setSectionsData(map, undefined)
    expect(sources.get(SECTIONS_SOURCE)!.setData).toHaveBeenLastCalledWith({
      type: 'FeatureCollection',
      features: [],
    })
    expect(raw.setFilter).toHaveBeenLastCalledWith(SECTIONS_SELECTED, ['==', ['get', 'code'], ''])
  })

  it('removes everything it added', () => {
    const { map, sources, layers } = fakeMap()
    removeSectionsLayer(map) // nothing yet: fine
    addSectionsLayer(map)
    removeSectionsLayer(map)
    expect(layers.size).toBe(0)
    expect(sources.size).toBe(0)
  })
})

describe('useSections', () => {
  function wrapper({ children }: { children: ReactNode }) {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    return <QueryClientProvider client={client}>{children}</QueryClientProvider>
  }

  it('fetches the visible box, rounded, for the property type', async () => {
    const spy = stubApi({ 'GET /api/v1/map/sections': () => ({ body: DATA }) })
    const { result } = renderHook(() => useSections([-0.58123, 44.83, -0.57, 44.84], 'house'), {
      wrapper,
    })
    await waitFor(() => expect(result.current.data).toEqual(DATA))
    expect(sent(spy)).toContain(
      'GET /api/v1/map/sections?bbox=-0.581%2C44.830%2C-0.570%2C44.840&kind=house',
    )
  })

  it('waits for a box', () => {
    const spy = stubApi({})
    const { result } = renderHook(() => useSections(null), { wrapper })
    expect(result.current.fetchStatus).toBe('idle')
    expect(spy).not.toHaveBeenCalled()
  })
})
