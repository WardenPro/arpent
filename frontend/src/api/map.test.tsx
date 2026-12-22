import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { holdReplies, sent, stubApi } from '../test/utils'
import {
  useCommunes,
  useMapListings,
  useSearchPins,
  useZoneCompare,
  type Bbox,
  type MapKind,
} from './map'

it('keeps prices during a pan and clears every layer before displaying rents', async () => {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const routes = {
    'GET /api/v1/map/communes': () => ({ body: { communes: [{ insee: '54395' }] } }),
    'GET /api/v1/map/listings': () => ({ body: { listings: [{ id: 'sale' }] } }),
  }
  stubApi(routes)
  const { result, rerender } = renderHook(
    ({ bbox, kind }: { bbox: Bbox; kind: MapKind }) => [
      useCommunes(bbox, kind),
      useMapListings(bbox, kind, true),
      useSearchPins({ kind, city: 'Nancy' }, bbox),
    ],
    { wrapper, initialProps: { bbox: [6.16, 48.68, 6.18, 48.7], kind: 'for_sale' } },
  )
  await waitFor(() => expect(result.current.every((q) => q.isSuccess)).toBe(true))
  const previous = result.current.map((q) => q.data)
  expect(client.getQueriesData({ queryKey: ['map', 'pins'] }).map(([, data]) => data)).toEqual([
    previous[2],
  ])

  const hold = holdReplies()
  stubApi({
    'GET /api/v1/map/communes': hold.reply({ communes: [] }),
    'GET /api/v1/map/listings': hold.reply({ listings: [] }),
  })
  const bbox: Bbox = [6.17, 48.68, 6.19, 48.7]
  rerender({ bbox, kind: 'for_sale' })
  expect(result.current.every((q) => q.isPlaceholderData)).toBe(true)
  expect(result.current.map((q) => q.data)).toEqual(previous)
  rerender({ bbox, kind: 'for_rent' })
  expect(result.current.every((q) => q.isPending && q.data === undefined)).toBe(true)
  hold.release()
  await waitFor(() => expect(result.current.every((q) => q.isSuccess)).toBe(true))
})

it('keeps no figure of the other rentals, and asks no side of a sale', async () => {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const routes = {
    'GET /api/v1/map/communes': () => ({ body: { communes: [] } }),
    'GET /api/v1/map/listings': () => ({ body: { listings: [] } }),
    'GET /api/v1/map/zones/compare': () => ({ body: { zones: [] } }),
  }
  const spy = stubApi(routes)
  type Asked = { kind: MapKind; furnished?: boolean; bbox?: Bbox; codes?: string[] }
  const { result, rerender } = renderHook(
    ({ kind, furnished, bbox = [6.16, 48.68, 6.18, 48.7], codes = ['54395'] }: Asked) => [
      useCommunes(bbox, kind, furnished),
      useMapListings(bbox, kind, true, furnished),
      useZoneCompare(codes, 'all', furnished),
    ],
    { wrapper, initialProps: { kind: 'for_rent', furnished: true } as Asked },
  )
  await waitFor(() => expect(result.current.every((q) => q.isSuccess)).toBe(true))
  // Each answer under its own name: none is read as another's.
  for (const name of ['communes', 'listings', 'zones'])
    expect(client.getQueriesData({ queryKey: ['map', name] })).toHaveLength(1)

  const hold = holdReplies()
  stubApi({
    'GET /api/v1/map/communes': hold.reply({ communes: [] }),
    'GET /api/v1/map/listings': hold.reply({ listings: [] }),
    'GET /api/v1/map/zones/compare': hold.reply({ zones: [] }),
  })
  // Another place, the same rentals: the last figures stay while the next ones load.
  const moved = { bbox: [6.17, 48.68, 6.19, 48.7] as Bbox, codes: ['54395', '54547'] }
  rerender({ kind: 'for_rent', furnished: true, ...moved })
  expect(result.current.every((q) => q.isPlaceholderData)).toBe(true)
  rerender({ kind: 'for_rent', furnished: false, ...moved })
  expect(result.current.every((q) => q.isPending && q.data === undefined)).toBe(true)
  hold.release()
  await waitFor(() => expect(result.current.every((q) => q.isSuccess)).toBe(true))

  const sale = stubApi(routes)
  rerender({ kind: 'for_sale', furnished: true })
  await waitFor(() => expect(sent(sale).length).toBeGreaterThanOrEqual(2))
  const map = [...sent(spy), ...sent(sale)].filter((r) => /map\/(communes|listings)/.test(r))
  expect(map.filter((r) => r.includes('for_rent') && r.includes('furnished=true'))).toHaveLength(2)
  expect(map.filter((r) => r.includes('for_sale'))).toHaveLength(2)
  expect(map.filter((r) => /for_sale.*furnished/.test(r))).toEqual([])
})
