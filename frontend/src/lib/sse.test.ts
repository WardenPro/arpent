import { describe, expect, it } from 'vitest'
import { parseBlock, readSse } from './sse'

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

  it('skips comments and broken JSON', () => {
    expect(parseBlock(': keep-alive')).toBeNull()
    expect(parseBlock('event: x\ndata: {nope')).toBeNull()
  })
})
