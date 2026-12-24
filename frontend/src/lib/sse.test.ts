import { afterEach, describe, expect, it, vi } from 'vitest'
import { liveStream } from '../test/utils'
import { parseBlock, readSse, SILENCE_MS } from './sse'

function stream(chunks: string[]): ReadableStream<Uint8Array> {
  const enc = new TextEncoder()
  return new ReadableStream({
    start(c) {
      for (const chunk of chunks) c.enqueue(enc.encode(chunk))
      c.close()
    },
  })
}

describe('readSse', () => {
  it('reassembles events split across chunks, CRLF included', async () => {
    const out = []
    for await (const e of readSse(
      stream([
        'event: tok',
        'en\r\ndata: {"text":"é',
        '"}\r\n\r\nevent: done\ndata: {}\n\n',
        'data: 1',
      ]),
    ))
      out.push(e)
    expect(out).toEqual([
      { event: 'token', data: { text: 'é' } },
      { event: 'done', data: {} },
      { event: 'message', data: 1 },
    ])
  })

  it('keeps a letter whose bytes come in two chunks, and goes past an extra blank line', async () => {
    const bytes = new TextEncoder().encode('data: "é"\n\n\n\ndata: 2\n\ndata: 3\n\n')
    const half = bytes.indexOf(0xc3) + 1
    const body = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(bytes.slice(0, half))
        c.enqueue(bytes.slice(half))
        c.close()
      },
    })
    const out = []
    for await (const e of readSse(body)) out.push(e.data)
    expect(out).toEqual(['é', 2, 3])
  })

  it('skips comments and broken JSON', () => {
    expect(parseBlock(': keep-alive')).toBeNull()
    expect(parseBlock('event: x\ndata: {nope')).toBeNull()
  })
})

describe('a stream that falls silent', () => {
  afterEach(() => vi.useRealTimers())

  /** Reads `line` to its end; says what came, and how it ended. */
  function listen(line: ReturnType<typeof liveStream>) {
    const heard: unknown[] = []
    let end: unknown = null
    void (async () => {
      for await (const e of readSse(line.stream)) heard.push(e.data)
      end = 'closed'
    })().catch((err: unknown) => {
      end = err
    })
    return { heard, end: () => end }
  }

  it('is lost after a while, and its connection closed', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const line = liveStream()
    const reading = listen(line)
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    line.say('token', 1)
    await vi.advanceTimersByTimeAsync(0)
    expect(reading.heard).toEqual([1])
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    expect(reading.end()).toBeNull()
    // A comment says nothing to the page, but that the connection holds.
    line.ping()
    await vi.advanceTimersByTimeAsync(SILENCE_MS - 1)
    expect(reading.end()).toBeNull()
    expect(line.left).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1)
    expect(reading.end()).toEqual(new Error('connexion muette'))
    expect(reading.heard).toEqual([1])
    expect(line.left).toHaveBeenCalledOnce()
    expect(vi.getTimerCount()).toBe(0)
  })

  it('has more than two of the server’s comments to be heard', () => {
    expect(SILENCE_MS).toBeGreaterThan(2 * 15_000)
  })

  it('ends without a word when it is closed or broken', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    const closed = liveStream()
    const reading = listen(closed)
    closed.say('done', 2)
    closed.end()
    await vi.waitFor(() => expect(reading.end()).toBe('closed'))
    expect(reading.heard).toEqual([2])
    const broken = liveStream()
    const other = listen(broken)
    broken.drop()
    await vi.waitFor(() => expect(other.end()).toEqual(new TypeError('network error')))
    expect(vi.getTimerCount()).toBe(0)
  })
})
