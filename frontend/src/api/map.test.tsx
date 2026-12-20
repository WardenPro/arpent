import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { holdReplies, stubApi } from '../test/utils'
import { useCommunes, useMapListings, useSearchPins, type Bbox, type MapKind } from './map'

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
