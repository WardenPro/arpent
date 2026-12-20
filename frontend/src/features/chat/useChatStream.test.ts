import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { holdReplies, stubApi } from '../../test/utils'
import { reduce, useChatStream, type LiveAnswer } from './useChatStream'

afterEach(() => vi.restoreAllMocks())

const tool = (id: string, name: string) =>
  ({ event: 'tool_start', data: { id, name, arguments: {} } }) as const

const START: LiveAnswer = {
  question: 'Q',
  documents: [],
  baseline: 0,
  finished: false,
  started: 0,
  text: '',
  tools: [],
  blocks: [],
  error: null,
}

describe('reduce', () => {
  it('starts a new paragraph after each tool, as the stored answer is drawn', () => {
    let live = reduce(START, tool('t0', 'search'))
    expect(live.text).toBe('')
    live = reduce(live, { event: 'token', data: { text: 'Je cherche.' } })
    live = reduce(live, tool('t1', 'search'))
    live = reduce(live, tool('t2', 'get_listing'))
    live = reduce(live, { event: 'token', data: { text: 'Page 1 récupérée.' } })
    expect(live.text).toBe('Je cherche.\n\nPage 1 récupérée.')
    expect(live.tools.map((t) => t.id)).toEqual(['t0', 't1', 't2'])
  })
})

describe('useChatStream', () => {
  it('does not carry a pending reply over to another conversation', async () => {
    const hold = holdReplies()
    stubApi({
      'POST /api/v1/chats/c1/messages': async () => {
        await hold.reply(null)()
        return { sse: [['done', { text: 'Réponse de la première conversation.' }]] }
      },
    })
    const client = new QueryClient()
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children)
    const { result, rerender } = renderHook((id: string) => useChatStream(id), {
      wrapper,
      initialProps: 'c1',
    })
    let request: Promise<void>
    act(() => {
      request = result.current.send('Question sur Nancy')
    })
    expect(result.current.live?.question).toBe('Question sur Nancy')
    rerender('c2')
    expect(result.current.live).toBeNull()
    await act(async () => {
      hold.release()
      await request
    })
    expect(result.current.live).toBeNull()
    expect(result.current.busy).toBe(false)
  })

  it('refreshes the profile and the documents the assistant may have written', async () => {
    stubApi({
      'POST /api/v1/chats/c1/messages': () => ({
        sse: [['done', { text: 'C’est noté.' }]],
      }),
      'GET /api/v1/chats/c1': () => ({ body: { id: 'c1', messages: [], pending: false } }),
    })
    const client = new QueryClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children)
    const { result } = renderHook(() => useChatStream('c1'), { wrapper })
    await act(() => result.current.send('Retiens mon apport : 40 000 €'))
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['me', 'profile'] })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['documents'] })
  })
})
