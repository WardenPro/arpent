import { afterEach, describe, expect, it, vi } from 'vitest'
import { SILENCE_MS } from '../lib/sse'
import { liveStream, stubApi } from '../test/utils'
import { followAnswer, streamMessage } from './chats'
import { ApiError, setCsrfToken } from './client'

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

/** A `fetch` that never answers, and gives up when told to. */
function deaf() {
  const spy = vi.fn(
    (_url: string, init: RequestInit) =>
      new Promise<Response>((_, reject) => {
        init.signal!.addEventListener('abort', () => reject(new Error('aborted')))
      }),
  )
  vi.stubGlobal('fetch', spy)
  return spy
}

describe('the stream of an answer', () => {
  it('sends the question as JSON, with the token the server asks for', async () => {
    setCsrfToken('jeton')
    const spy = stubApi({ 'POST /api/v1/chats/c1/messages': () => ({ sse: [] }) })
    expect(await streamMessage('c1', { text: 'Q' }, vi.fn())).toBe(true)
    setCsrfToken('')
    expect(spy.mock.calls[0]![1]).toMatchObject({
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': 'jeton' },
      body: '{"text":"Q"}',
    })
  })

  it('leaves nothing behind when the network fails', async () => {
    vi.useFakeTimers()
    const { signal } = new AbortController()
    const listens = vi.spyOn(signal, 'addEventListener')
    const forgets = vi.spyOn(signal, 'removeEventListener')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
    await expect(followAnswer('c1', vi.fn(), signal)).rejects.toThrow('Failed to fetch')
    expect(vi.getTimerCount()).toBe(0)
    expect(listens).toHaveBeenCalledOnce()
    expect(forgets.mock.calls).toEqual(listens.mock.calls)
  })

  it('a question the server never answers is given up, like a silent stream', async () => {
    vi.useFakeTimers()
    const spy = deaf()
    let end: unknown = null
    streamMessage('c1', { text: 'Q' }, vi.fn()).catch((e: unknown) => (end = e))
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    expect(end).toBeNull()
    await vi.advanceTimersByTimeAsync(1)
    expect(end).toEqual(new Error('aborted'))
    expect(spy).toHaveBeenCalledOnce()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('closes when the page leaves it, before the answer and during it', async () => {
    deaf()
    const early = new AbortController()
    const waiting = followAnswer('c1', vi.fn(), early.signal)
    early.abort()
    await expect(waiting).rejects.toThrow('aborted')

    const line = liveStream()
    const spy = stubApi({ 'GET /api/v1/chats/c1/stream': () => ({ stream: line.stream }) })
    const later = new AbortController()
    const heard = vi.fn()
    const reading = followAnswer('c1', heard, later.signal)
    line.say('token', { text: 'a' })
    await vi.waitFor(() => expect(heard).toHaveBeenCalledOnce())
    const { signal } = spy.mock.calls[0]![1]!
    expect(signal!.aborted).toBe(false)
    later.abort()
    expect(signal!.aborted).toBe(true)
    line.end()
    expect(await reading).toBe(true)
  })

  it('an answer longer than the limit is not cut while it speaks', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const line = liveStream()
    const spy = stubApi({ 'GET /api/v1/chats/c1/stream': () => ({ stream: line.stream }) })
    const reading = followAnswer('c1', vi.fn())
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    line.ping()
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    expect(spy.mock.calls[0]![1]!.signal!.aborted).toBe(false)
    line.end()
    expect(await reading).toBe(true)
  })

  it('says there is nothing to follow, or why it was refused', async () => {
    stubApi({ 'GET /api/v1/chats/c1/stream': () => ({ status: 204 }) })
    expect(await followAnswer('c1', vi.fn())).toBe(false)
    stubApi({
      'GET /api/v1/chats/c1/stream': () => ({ status: 404, body: { detail: 'introuvable' } }),
    })
    await expect(followAnswer('c1', vi.fn())).rejects.toEqual(new ApiError(404, 'introuvable'))
    stubApi({ 'GET /api/v1/chats/c1/stream': () => ({ status: 502 }) })
    await expect(followAnswer('c1', vi.fn())).rejects.toEqual(new ApiError(502, 'Erreur 502'))
  })
})
