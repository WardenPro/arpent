import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { chatQuery, type StreamEvent } from '../../api/chats'
import type { PendingAnswer } from '../../api/client'
import { holdReplies, liveStream, makeMessage, sent, stubApi } from '../../test/utils'
import { NOT_SENT, reduce, useChatStream, type LiveAnswer } from './useChatStream'

afterEach(() => {
  vi.restoreAllMocks()
  vi.useRealTimers()
})

const tool = (id: string, name: string) =>
  ({ event: 'tool_start', data: { id, name, arguments: {} } }) as const

const START: LiveAnswer = {
  question: 'Q',
  documents: [],
  baseline: 0,
  finished: false,
  lost: false,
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

  it('keeps whom a consultation asks, then who answered, or nobody once refused', () => {
    const who = { agent: 'b', name: 'Budget', initials: 'CB', color: '#b4581c', question: 'Q ?' }
    const start = (id: string): StreamEvent => ({
      event: 'tool_start',
      data: { id, name: 'consult_agents', arguments: {}, consulted: [who] },
    })
    const end = { name: 'consult_agents', duration_ms: 5, preview: '' }
    let live = reduce(reduce(START, start('t0')), start('t1'))
    expect(live.tools.map((t) => t.consulted)).toEqual([[who], [who]])
    const answered = { ...who, ok: true, tools: ['dvf'] }
    live = reduce(live, {
      event: 'tool_end',
      data: { ...end, id: 't0', ok: true, consulted: [answered] },
    })
    live = reduce(live, { event: 'tool_end', data: { ...end, id: 't1', ok: false } })
    expect(live.tools.map((t) => [t.ok, t.consulted])).toEqual([
      [true, [answered]],
      [false, undefined],
    ])
  })
})

const POST = 'POST /api/v1/chats/c1/messages'
const FOLLOW = 'GET /api/v1/chats/c1/stream'
const READ = 'GET /api/v1/chats/c1'
const PENDING: PendingAnswer = { status: 'running', created_at: 40, started_at: 41 }

/** The stored conversation: the question, then its answer. */
const stored = (question: string, answer?: string) => ({
  body: {
    chat: { id: 'c1' },
    pending: null,
    messages: [
      makeMessage(1, { content: question }),
      ...(answer ? [makeMessage(2, { role: 'assistant', content: answer })] : []),
    ],
  },
})
const token = (text: string) => ({ event: 'token', data: { text } })
const turn = (question: string, events: { event: string; data: unknown }[], baseline = 0) =>
  ({ question, started_at: 41, baseline, events }) as const

function session() {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children)
  const open = (onBlock?: (b: unknown) => void, pending?: PendingAnswer) =>
    renderHook((p: PendingAnswer | undefined) => useChatStream('c1', onBlock, p), {
      wrapper,
      initialProps: pending,
    })
  return { client, wrapper, open }
}

describe('useChatStream', () => {
  it('keeps the first words and follows the same stream across a trip to Documents', async () => {
    const { open } = session()
    const line = liveStream()
    const spy = stubApi({
      [POST]: () => ({ stream: line.stream }),
      [READ]: () => stored('Où chercher ?', 'À Nancy ou à Metz.'),
    })
    const page = open()
    const request = page.result.current.send('Où chercher ?')
    line.say('token', { text: 'À' })
    await waitFor(() => expect(page.result.current.live?.text).toBe('À'))
    page.unmount()
    line.say('token', { text: ' Nancy' })
    const back = open()
    await waitFor(() => expect(back.result.current.live?.text).toBe('À Nancy'))
    expect(back.result.current.busy).toBe(true)
    await back.result.current.send('Où chercher ?')
    line.say('token', { text: ' ou à Metz.' })
    await waitFor(() => expect(back.result.current.live?.text).toBe('À Nancy ou à Metz.'))
    line.say('done', { text: '' })
    line.end()
    await request
    await waitFor(() => expect(back.result.current.live).toBeNull())
    expect(sent(spy)).toEqual([POST, READ])
  })

  it('does not carry a pending reply over to another conversation', async () => {
    const line = liveStream()
    stubApi({
      [POST]: () => ({ stream: line.stream }),
      [READ]: () => stored('Question sur Nancy', 'Réponse de la première conversation.'),
    })
    const { client, wrapper } = session()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const show = vi.fn()
    const { result, rerender } = renderHook((id: string) => useChatStream(id, show), {
      wrapper,
      initialProps: 'c1',
    })
    rerender('c2')
    rerender('c1')
    expect(invalidate).not.toHaveBeenCalled()
    let request: Promise<void>
    act(() => {
      request = result.current.send('Question sur Nancy')
    })
    await waitFor(() => expect(result.current.live?.question).toBe('Question sur Nancy'))
    expect(invalidate).not.toHaveBeenCalled()
    rerender('c2')
    expect(invalidate).toHaveBeenCalledOnce()
    expect(invalidate).toHaveBeenCalledWith({ queryKey: ['chats'] })
    expect(result.current.live).toBeNull()
    await act(async () => {
      line.say('ui_block', { type: 'listings', title: 'Nancy', listing_ids: ['a'] })
      line.say('done', { text: '' })
      line.end()
      await request
    })
    expect(result.current.live).toBeNull()
    expect(result.current.busy).toBe(false)
    expect(show).not.toHaveBeenCalled()
  })

  it.each([
    ['action', true],
    ['listings', false],
  ])('a block « %s »: the account is read again, %s', async (type, again) => {
    stubApi({
      [POST]: () => ({
        sse: [
          ['token', { text: 'C’est fait.', type: 'action' }],
          ['ui_block', { type }],
          ['done', { text: '' }],
        ],
      }),
      [READ]: () => stored('Ajoute-la', 'C’est fait.'),
    })
    const { client, open } = session()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const { result } = open()
    await act(() => result.current.send('Ajoute-la'))
    const favorites = invalidate.mock.calls.filter(
      ([filters]) => String(filters?.queryKey) === 'me,favorites',
    )
    expect(favorites).toHaveLength(again ? 1 : 0)
  })

  it('opens a panel only for a block delivered to the visible page', async () => {
    const { client, open } = session()
    const hold = holdReplies()
    const show = vi.fn()
    const block = { type: 'listings', title: 'Nancy', listing_ids: ['a'] }
    const spy = stubApi({
      [POST]: async () => {
        await hold.reply(null)()
        return {
          sse: [
            ['token', { text: 'Voici' }],
            ['ui_block', block],
            ['done', { text: '' }],
          ],
        }
      },
      [READ]: () => stored('Nancy', 'Voici'),
    })
    const page = open(show)
    const request = page.result.current.send('Nancy')
    page.unmount()
    hold.release()
    await request
    expect(show).not.toHaveBeenCalled()
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeNull()
    const back = open(show)
    await act(() => back.result.current.send('Nancy'))
    expect(show).toHaveBeenCalledExactlyOnceWith(block)
    back.unmount()
    // A page without a panel to open.
    const plain = open()
    await act(() => plain.result.current.send('Nancy'))
    expect(sent(spy)).toEqual([POST, READ, POST, READ, POST, READ])
  })

  it('opens the panel of the conversation the page went to', async () => {
    const block = { type: 'listings', title: 'Metz', listing_ids: ['a'] }
    stubApi({
      'POST /api/v1/chats/c2/messages': () => ({
        sse: [
          ['ui_block', block],
          ['done', { text: '' }],
        ],
      }),
      'GET /api/v1/chats/c2': () => stored('Metz', 'Voici'),
    })
    const show = vi.fn()
    const { wrapper } = session()
    const { result, rerender } = renderHook((id: string) => useChatStream(id, show), {
      wrapper,
      initialProps: 'c1',
    })
    rerender('c2')
    await act(() => result.current.send('Metz'))
    expect(show).toHaveBeenCalledExactlyOnceWith(block)
  })

  it('keeps the finished reply until the saved turn loads and respects logout during that fetch', async () => {
    const { client, open } = session()
    const hold = holdReplies()
    stubApi({
      [POST]: () => ({
        sse: [
          ['ui_block', { type: 'listings', title: 'Nancy', listing_ids: ['a'] }],
          ['done', { text: '' }],
        ],
      }),
      [READ]: hold.reply(stored('Nancy').body),
    })
    const page = open()
    const request = page.result.current.send('Nancy')
    await waitFor(() =>
      expect(page.result.current.live).toMatchObject({
        finished: true,
        error: null,
        blocks: [{ title: 'Nancy' }],
      }),
    )
    page.unmount()
    client.clear()
    hold.release()
    await request
    expect(client.getQueryCache().getAll()).toHaveLength(0)
  })

  it.each(['token', 'failure'])(
    'does not repopulate the cache with a late %s after signing out',
    async (event) => {
      const { client, open } = session()
      const hold = holdReplies()
      const spy = stubApi({
        [POST]: async () => {
          await hold.reply(null)()
          if (event === 'failure') throw new Error('offline')
          return { sse: [['token', { text: 'Ancien compte' }]] }
        },
      })
      const page = open()
      const request = page.result.current.send('Question privée')
      await waitFor(() => expect(page.result.current.busy).toBe(true))
      page.unmount()
      client.clear()
      hold.release()
      await request
      expect(client.getQueryCache().getAll()).toHaveLength(0)
      expect(sent(spy)).toEqual([POST])
    },
  )

  it('refreshes the profile and the documents the assistant may have written', async () => {
    stubApi({
      [POST]: () => ({ sse: [['done', { text: 'C’est noté.' }]] }),
      [READ]: () => stored('Retiens mon apport : 40 000 €', 'C’est noté.'),
    })
    const { client, open } = session()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const { result } = open()
    await act(() => result.current.send('Retiens mon apport : 40 000 €'))
    for (const queryKey of [['chats'], ['me', 'month'], ['me', 'profile'], ['documents']])
      expect(invalidate).toHaveBeenCalledWith({ queryKey })
  })
})

describe('a connection that drops', () => {
  const LISTINGS = (title: string) => ({ type: 'listings', title, listing_ids: ['a'] })
  const block = (title: string) => ({ event: 'ui_block', data: LISTINGS(title) })

  it('comes back to the answer from its first word, and only what is new opens a panel', async () => {
    const first = liveStream()
    const second = liveStream()
    const spy = stubApi({
      [POST]: () => ({ stream: first.stream }),
      [FOLLOW]: () => ({ stream: second.stream }),
      [READ]: () => stored('Nancy ?', 'Deux biens à Nancy.'),
    })
    const show = vi.fn()
    const { open } = session()
    const { result } = open(show)
    const documents = [{ id: 'd1', name: 'dpe.pdf', image: false }]
    let request!: Promise<void>
    act(() => {
      request = result.current.send('Nancy ?', null, documents)
    })
    first.say('token', { text: 'Deux' })
    first.say('ui_block', LISTINGS('un'))
    await waitFor(() => expect(result.current.live?.blocks).toHaveLength(1))
    const { started } = result.current.live!
    first.drop()
    // What was already said stays on the page meanwhile.
    await waitFor(() => expect(result.current.live?.lost).toBe(true))
    expect(result.current.live).toMatchObject({ text: 'Deux', error: null })
    expect(result.current.busy).toBe(true)
    second.say(
      'turn',
      turn('Nancy ?', [token('Deux'), block('un'), token(' biens'), block('deux')]),
    )
    await waitFor(() => expect(result.current.live?.text).toBe('Deux biens'))
    expect(result.current.live).toMatchObject({
      lost: false,
      documents,
      tools: [],
      blocks: [LISTINGS('un'), LISTINGS('deux')],
      // The page would jump to its end on another start time (`followKey`).
      started,
    })
    second.say('token', { text: ' à Nancy.' })
    await waitFor(() => expect(result.current.live?.text).toBe('Deux biens à Nancy.'))
    second.say('done', { text: '' })
    second.end()
    await act(() => request)
    await waitFor(() => expect(result.current.live).toBeNull())
    expect(show.mock.calls).toEqual([[LISTINGS('un')], [LISTINGS('deux')]])
    expect(sent(spy)).toEqual([POST, FOLLOW, READ])
  })

  it('is taken for one when the stream closes before the last word (the site restarts)', async () => {
    let restarted = false
    const spy = stubApi({
      [POST]: () => ({ sse: [['token', { text: 'Je ' }]] }),
      [FOLLOW]: () => {
        if (restarted) return { status: 204 }
        restarted = true
        return { status: 502 }
      },
      [READ]: () => stored('Nancy ?', 'Je '),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?'))
    await waitFor(() => expect(result.current.live).toBeNull())
    expect(sent(spy)).toEqual([POST, FOLLOW, FOLLOW, READ])
  })

  it('tries again less and less often, and at once when the network comes back', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let online = false
    const spy = stubApi({
      [POST]: () => {
        throw new TypeError('Failed to fetch')
      },
      [FOLLOW]: () => {
        if (!online) throw new TypeError('Failed to fetch')
        return { status: 204 }
      },
      [READ]: () => stored('Nancy ?'),
    })
    const listens = vi.spyOn(window, 'addEventListener')
    const forgets = vi.spyOn(window, 'removeEventListener')
    const waiting = (spy: typeof listens | typeof forgets) =>
      spy.mock.calls.filter(([event]) => event === 'online').map(([, listener]) => listener)
    const { client, open } = session()
    const { result } = open()
    let request!: Promise<void>
    act(() => {
      request = result.current.send('Nancy ?')
    })
    const tries = () => sent(spy).filter((r) => r === FOLLOW).length
    const after = async (ms: number) => {
      await act(() => vi.advanceTimersByTimeAsync(ms))
      return tries()
    }
    expect(await after(499)).toBe(0)
    expect(await after(1)).toBe(1)
    expect(await after(999)).toBe(1)
    expect(await after(1)).toBe(2)
    expect(await after(2_000 + 4_000 + 8_000)).toBe(5)
    expect(await after(9_999)).toBe(5)
    expect(await after(1)).toBe(6) // never more than ten seconds apart
    expect(await after(10_000)).toBe(7)
    online = true
    const timers = vi.getTimerCount()
    window.dispatchEvent(new Event('online'))
    expect(vi.getTimerCount()).toBe(timers - 1) // and the wait's own
    expect(await after(0)).toBe(8)
    await act(() => request)
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeNull()
    // Each wait took its listener away with it (React Query keeps one of its own).
    const waits = waiting(listens).filter((l) => waiting(forgets).includes(l))
    expect(waits).toHaveLength(8)
  })

  it('counts the tries afresh once the answer was followed again', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let calls = 0
    const spy = stubApi({
      [POST]: () => ({ sse: [['token', { text: 'a' }]] }),
      [FOLLOW]: () => {
        calls += 1
        if (calls < 4) return { status: 503 }
        if (calls === 4) return { sse: [['turn', turn('Q', [token('a')])]] }
        return { sse: [['turn', turn('Q', [token('ab'), { event: 'done', data: {} }])]] }
      },
      [READ]: () => stored('Q', 'ab'),
    })
    const { client, open } = session()
    const { result } = open()
    let request!: Promise<void>
    act(() => {
      request = result.current.send('Q')
    })
    await act(() => vi.advanceTimersByTimeAsync(500 + 1_000 + 2_000 + 4_000))
    expect(calls).toBe(4)
    await act(() => vi.advanceTimersByTimeAsync(500))
    expect(calls).toBe(5)
    await act(() => request)
    expect(sent(spy).at(-1)).toBe(READ)
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeNull()
  })

  it('is not opened again for someone who signed out meanwhile', async () => {
    const line = liveStream()
    const spy = stubApi({
      [POST]: () => ({ stream: line.stream }),
      [FOLLOW]: () => ({ status: 204 }),
    })
    const { client, open } = session()
    const { result } = open()
    let request!: Promise<void>
    act(() => {
      request = result.current.send('Nancy ?')
    })
    line.say('token', { text: 'Deux' })
    line.drop()
    await waitFor(() => expect(result.current.live?.lost).toBe(true))
    act(() => {
      client.clear()
      window.dispatchEvent(new Event('online'))
    })
    await act(() => request)
    expect(sent(spy)).toEqual([POST])
  })

  it('does not take a conversation read before the answer for the one with it', async () => {
    const early = holdReplies()
    const elsewhere = holdReplies()
    let reads = 0
    stubApi({
      [POST]: () => ({ sse: [['done', { text: '' }]] }),
      [READ]: () => {
        reads += 1
        return reads === 1 ? early.reply({ messages: [], pending: null })() : stored('Q', 'Voici.')
      },
    })
    const { client, open } = session()
    const other = client.fetchQuery({ queryKey: ['notes'], queryFn: elsewhere.reply('lues') })
    void client.fetchQuery(chatQuery('c1')).catch(() => undefined)
    await waitFor(() => expect(reads).toBe(1))
    const { result } = open()
    await act(() => result.current.send('Q'))
    early.release()
    expect(reads).toBe(2)
    expect(client.getQueryData(['chat', 'c1'])).toMatchObject({ messages: [{}, {}] })
    // Nothing else being read is dropped for it.
    elsewhere.release()
    expect(await other).toEqual({ body: 'lues' })
  })

  it('reads the conversation again until it answers, the whole reply on the page meanwhile', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    let reads = 0
    stubApi({
      [POST]: () => ({
        sse: [
          ['token', { text: 'Voici.' }],
          ['done', { text: '' }],
        ],
      }),
      [READ]: () => {
        reads += 1
        if (reads < 3) throw new TypeError('Failed to fetch')
        return stored('Q', 'Voici.')
      },
    })
    const { client, open } = session()
    const { result } = open()
    let request!: Promise<void>
    act(() => {
      request = result.current.send('Q')
    })
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(reads).toBe(1)
    expect(client.getQueryData(['chat-stream', 'c1'])).toMatchObject({
      text: 'Voici.',
      finished: true,
      lost: false,
    })
    // Less and less often, like the stream.
    await act(() => vi.advanceTimersByTimeAsync(500))
    expect(reads).toBe(2)
    await act(() => vi.advanceTimersByTimeAsync(999))
    expect(reads).toBe(2)
    await act(() => vi.advanceTimersByTimeAsync(1))
    await act(() => request)
    expect(reads).toBe(3)
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeNull()
    expect(client.getQueryData(['chat', 'c1'])).toMatchObject({ messages: [{}, {}] })
  })

  it('says so when the question never got there, whatever else the conversation holds', async () => {
    stubApi({
      [POST]: () => {
        throw new TypeError('Failed to fetch')
      },
      [FOLLOW]: () => ({ status: 204 }),
      // Asked before, word for word: not this one.
      [READ]: () => stored('Nancy ?', 'Voici.'),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?', null, [], 2))
    await waitFor(() =>
      expect(result.current.live).toMatchObject({ question: 'Nancy ?', error: NOT_SENT }),
    )
    expect(result.current.busy).toBe(false)
  })

  it('gives the server’s own word for a question it broke on', async () => {
    stubApi({
      [POST]: () => ({ status: 500, body: { detail: 'base verrouillée' } }),
      [FOLLOW]: () => ({ status: 204 }),
      [READ]: () => ({ body: { chat: { id: 'c1' }, messages: [], pending: null } }),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?'))
    await waitFor(() => expect(result.current.live?.error).toBe('base verrouillée'))
  })

  it('does not insist on a question the server refused', async () => {
    const spy = stubApi({
      [POST]: () => ({ status: 429, body: { detail: 'trop de messages' } }),
      [READ]: () => ({ body: { chat: { id: 'c1' }, messages: [], pending: null } }),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?'))
    await waitFor(() => expect(result.current.live?.error).toBe('trop de messages'))
    expect(sent(spy)).toEqual([POST, READ])
  })

  it('keeps the first reason when the conversation is gone on coming back', async () => {
    stubApi({
      [POST]: () => ({ sse: [['token', { text: 'Je ' }]] }),
      [FOLLOW]: () => ({ status: 404, body: { detail: 'conversation introuvable' } }),
      [READ]: () => ({ status: 404, body: { detail: 'conversation introuvable' } }),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?'))
    await waitFor(() => expect(result.current.live).toMatchObject({ text: 'Je ', error: NOT_SENT }))
  })

  it('leaves the reason to the stored conversation once the question is in it', async () => {
    stubApi({
      [POST]: () => ({ sse: [['error', { message: 'le fournisseur a répondu 401' }]] }),
      [READ]: () => stored('Nancy ?'),
    })
    const { result } = session().open()
    await act(() => result.current.send('Nancy ?'))
    await waitFor(() => expect(result.current.live).toBeNull())
  })
})

describe('a page opened while an answer is being written', () => {
  it('draws all it already said, then goes on, without opening its cards again', async () => {
    const line = liveStream()
    const spy = stubApi({
      [FOLLOW]: () => ({ stream: line.stream }),
      [READ]: () => stored('Nancy ?', 'Deux biens.'),
    })
    const show = vi.fn()
    const { client, open } = session()
    const { result } = open(show, PENDING)
    expect(result.current.live).toBeNull()
    const card = { type: 'listings', title: 'Nancy', listing_ids: ['a'] }
    line.say('turn', turn('Nancy ?', [token('Deux'), { event: 'ui_block', data: card }], 4))
    await waitFor(() => expect(result.current.live?.text).toBe('Deux'))
    expect(result.current.live).toMatchObject({
      question: 'Nancy ?',
      documents: [],
      baseline: 4,
      started: 41,
      blocks: [card],
      error: null,
    })
    expect(result.current.busy).toBe(true)
    expect(show).not.toHaveBeenCalled()
    line.say('token', { text: ' biens.' })
    line.say('ui_block', { ...card, title: 'Metz' })
    await waitFor(() => expect(show).toHaveBeenCalledOnce())
    expect(show).toHaveBeenCalledWith({ ...card, title: 'Metz' })
    line.say('done', { text: '' })
    line.end()
    await waitFor(() => expect(client.getQueryData(['chat-stream', 'c1'])).toBeNull())
    expect(sent(spy).slice(0, 2)).toEqual([FOLLOW, READ])
  })

  it('draws nothing before it is told what was already said', async () => {
    const line = liveStream()
    const spy = stubApi({ [FOLLOW]: () => ({ stream: line.stream }) })
    const { result } = session().open(undefined, PENDING)
    line.say('token', { text: 'biens' })
    line.say('turn', turn('Nancy ?', [token('Deux biens')]))
    await waitFor(() => expect(result.current.live?.text).toBe('Deux biens'))
    expect(sent(spy)).toEqual([FOLLOW])
  })

  it('asks once and draws nothing when this server does not write it', async () => {
    const spy = stubApi({ [FOLLOW]: () => ({ status: 204 }) })
    const { client, open } = session()
    const { result, rerender } = open(undefined, PENDING)
    await waitFor(() => expect(sent(spy)).toEqual([FOLLOW]))
    rerender({ ...PENDING }) // the same answer, read again by the poll
    await new Promise((r) => setTimeout(r, 30))
    expect(sent(spy)).toEqual([FOLLOW])
    expect(result.current.live).toBeNull()
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeUndefined()
  })

  it('asks nothing when no answer is being written', async () => {
    const spy = stubApi()
    session().open()
    await new Promise((r) => setTimeout(r, 20))
    expect(sent(spy)).toEqual([])
  })

  it('leaves the answer alone once the page is left before a word came', async () => {
    const line = liveStream()
    stubApi({ [FOLLOW]: () => ({ stream: line.stream }) })
    const { client, open } = session()
    const page = open(undefined, PENDING)
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalled())
    await new Promise((r) => setTimeout(r, 20))
    page.unmount()
    const [, init] = vi.mocked(globalThis.fetch).mock.calls[0]!
    expect(init?.signal?.aborted).toBe(true)
    line.say('turn', turn('Nancy ?', [token('Deux')]))
    await new Promise((r) => setTimeout(r, 20))
    expect(client.getQueryData(['chat-stream', 'c1'])).toBeUndefined()
  })

  it('goes on following it once a word came, even when the page is left', async () => {
    const line = liveStream()
    const spy = stubApi({
      [FOLLOW]: () => ({ stream: line.stream }),
      [READ]: () => stored('Q', 'Deux.'),
    })
    const { open } = session()
    const page = open(undefined, PENDING)
    line.say('turn', turn('Q', [token('Deux')]))
    await waitFor(() => expect(page.result.current.live?.text).toBe('Deux'))
    page.unmount()
    expect(vi.mocked(globalThis.fetch).mock.calls[0]![1]?.signal?.aborted).toBe(false)
    line.say('token', { text: '.' })
    const back = open(undefined, PENDING)
    await waitFor(() => expect(back.result.current.live?.text).toBe('Deux.'))
    expect(sent(spy)).toEqual([FOLLOW]) // still the same stream
  })

  it('keeps trying to join on a bad connection', async () => {
    let calls = 0
    stubApi({
      [FOLLOW]: () => {
        calls += 1
        if (calls === 1) throw new TypeError('Failed to fetch')
        return { stream: line.stream }
      },
    })
    const line = liveStream()
    line.say('turn', turn('Q', [token('Deux')]))
    const { result } = session().open(undefined, PENDING)
    await waitFor(() => expect(result.current.live?.text).toBe('Deux'), { timeout: 3_000 })
  })
})
