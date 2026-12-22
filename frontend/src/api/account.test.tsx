import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { holdReplies, stubApi } from '../test/utils'
import { accountChanged, useDeleteSearch, useToggleFavorite } from './account'
import type { SavedListing } from './client'

const FAVORITES = ['me', 'favorites']
const SEARCHES = ['me', 'searches']
const AD: SavedListing = {
  id: 'ad1',
  title: 'T3',
  price: 310000,
  kind: 'for_sale',
  image: null,
  city: 'Nancy',
}

function hook<T>(use: () => T, seed: [string[], unknown][] = []) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  for (const [key, data] of seed) client.setQueryData(key, data)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { client, ...renderHook(use, { wrapper }) }
}

describe('the heart', () => {
  it('draws the ad among the favourites at once, as the server will start it', async () => {
    const hold = holdReplies()
    stubApi({ 'PUT /api/v1/me/favorites/ad1': hold.reply(null) })
    const other = { ...AD, id: 'other', stage: 'visit', note: 'Rappeler' }
    const { client, result } = hook(useToggleFavorite, [[FAVORITES, [other]]])
    act(() => result.current.mutate({ card: AD, on: true }))
    await waitFor(() =>
      expect(client.getQueryData(FAVORITES)).toEqual([
        { ...AD, stage: 'to_review', note: '' },
        other,
      ]),
    )
    hold.release()
    await waitFor(() => expect(result.current.isPending).toBe(false))
  })
})

describe('a deleted search', () => {
  it.each([
    ['leaves the others', [{ id: 's1' }, { id: 's2' }], [{ id: 's2' }]],
    ['leaves nothing when none was read', undefined, []],
  ])('%s', async (_, before, after) => {
    stubApi({ 'DELETE /api/v1/me/searches/s1': () => ({ status: 204 }) })
    const { client, result } = hook(useDeleteSearch, before ? [[SEARCHES, before]] : [])
    await act(() => result.current.mutateAsync('s1'))
    expect(client.getQueryData(SEARCHES)).toEqual(after)
  })
})

it('what the assistant changed is read again, and only that', () => {
  const { client } = hook(
    () => null,
    [
      [FAVORITES, []],
      [SEARCHES, []],
      [['me', 'recent'], []],
    ],
  )
  accountChanged(client)
  const stale = (key: string[]) => client.getQueryState(key)?.isInvalidated
  expect([FAVORITES, SEARCHES, ['me', 'recent']].map(stale)).toEqual([true, true, false])
})
