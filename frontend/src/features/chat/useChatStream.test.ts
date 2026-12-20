import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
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

function session() {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children)
  return { client, wrapper }
}

describe('useChatStream', () => {
  it('keeps the first words and follows the same stream across a trip to Documents', async () => {
    const { wrapper } = session()
    const open = () => renderHook(() => useChatStream('c1'), { wrapper })
    const { readable, writable } = new TransformStream<Uint8Array>()
    const writer = writable.getWriter()
    const token = (text: string) =>
      writer.write(
        new TextEncoder().encode('event: token\ndata: ' + JSON.stringify({ text }) + '\n\n'),
      )
    const post = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(readable))
    const page = open()
    const request = page.result.current.send('Où chercher ?')
    await token('À')
    await waitFor(() => expect(page.result.current.live?.text).toBe('À'))
    page.unmount()
    await token(' Nancy')
    const back = open()
    await waitFor(() => expect(back.result.current.live?.text).toBe('À Nancy'))
    expect(back.result.current.busy).toBe(true)
    await back.result.current.send('Où chercher ?')
    await token(' ou à Metz.')
    await waitFor(() => expect(back.result.current.live?.text).toBe('À Nancy ou à Metz.'))
    await writer.close()
    await request
    await waitFor(() => expect(back.result.current.live).toBeNull())
    expect(post).toHaveBeenCalledOnce()
  })

  it('does not carry a pending reply over to another conversation', async () => {
    const hold = holdReplies()
    stubApi({
      'POST /api/v1/chats/c1/messages': async () => {
        await hold.reply(null)()
        return {
          sse: [
            ['ui_block', { type: 'listings', title: 'Nancy', listing_ids: ['a'] }],
            ['done', { text: 'Réponse de la première conversation.' }],
          ],
        }
      },
    })
    const { wrapper } = session()
    const show = vi.fn()
    const { result, rerender } = renderHook((id: string) => useChatStream(id, show), {
      wrapper,
      initialProps: 'c1',
    })
    let request: Promise<void>
    act(() => {
      request = result.current.send('Question sur Nancy')
    })
    await waitFor(() => expect(result.current.live?.question).toBe('Question sur Nancy'))
    rerender('c2')
    expect(result.current.live).toBeNull()
    await act(async () => {
      hold.release()
      await request
    })
    expect(result.current.live).toBeNull()
    expect(result.current.busy).toBe(false)
    expect(show).not.toHaveBeenCalled()
  })

  it('does not repopulate the cache with a late token after signing out', async () => {
    const { client, wrapper } = session()
    const hold = holdReplies()
    stubApi({
      'POST /api/v1/chats/c1/messages': async () => {
        await hold.reply(null)()
        return { sse: [['token', { text: 'Ancien compte' }]] }
      },
    })
    const page = renderHook(() => useChatStream('c1'), { wrapper })
    const request = page.result.current.send('Question privée')
    await waitFor(() => expect(page.result.current.busy).toBe(true))
    page.unmount()
    client.clear()
    hold.release()
    await request
    expect(client.getQueryCache().getAll()).toHaveLength(0)
  })

  it('refreshes the profile and the documents the assistant may have written', async () => {
    stubApi({
      'POST /api/v1/chats/c1/messages': () => ({
        sse: [['done', { text: 'C’est noté.' }]],
      }),
      'GET /api/v1/chats/c1': () => ({ body: { id: 'c1', messages: [], pending: false } }),
    })
    const { client, wrapper } = session()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const { result } = renderHook(() => useChatStream('c1'), { wrapper })
    await act(() => result.current.send('Retiens mon apport : 40 000 €'))
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['me', 'profile'] })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['documents'] })
  })
})
