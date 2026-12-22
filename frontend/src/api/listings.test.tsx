import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { expect, it } from 'vitest'
import { makeCard, stubApi } from '../test/utils'
import { MAX_CARDS, useFavoriteCards } from './listings'

it('asks for the cards of many favourites in turns, each once, and keeps their order', async () => {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const asked: string[][] = []
  stubApi({
    'GET /api/v1/listings/cards': (url) => {
      const ids = url.searchParams.getAll('ids')
      asked.push(ids)
      return { body: ids.map((id) => makeCard(id)) }
    },
  })
  const ids = Array.from({ length: MAX_CARDS + 2 }, (_, i) => `a${i}`)
  const { result } = renderHook(() => useFavoriteCards(ids), { wrapper })
  await waitFor(() => expect(result.current.data?.map((c) => c.id)).toEqual(ids))
  expect(asked).toEqual([ids.slice(0, MAX_CARDS), ids.slice(MAX_CARDS)])
})
