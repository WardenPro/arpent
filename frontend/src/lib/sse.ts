/**
 * Server-sent events from a `fetch` body. `EventSource` cannot POST nor send
 * the CSRF header, and a chat message is a POST — so the stream is read by
 * hand: blocks separated by a blank line, `event:` and `data:` fields.
 */
export interface SseEvent {
  event: string
  data: unknown
}

export async function* readSse(body: ReadableStream<Uint8Array>): AsyncGenerator<SseEvent> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { value, done } = await reader.read()
    // `stream: true` keeps a multi-byte character split across chunks intact.
    if (value) buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n')
    let cut = buffer.indexOf('\n\n')
    while (cut >= 0) {
      const parsed = parseBlock(buffer.slice(0, cut))
      if (parsed) yield parsed
      buffer = buffer.slice(cut + 2)
      cut = buffer.indexOf('\n\n')
    }
    if (done) break
  }
  const last = parseBlock(buffer)
  if (last) yield last
}

export function parseBlock(block: string): SseEvent | null {
  let event = 'message'
  const data: string[] = []
  for (const line of block.split('\n')) {
    if (line.startsWith('event:')) event = line.slice(6).trim()
    else if (line.startsWith('data:')) data.push(line.slice(5).trimStart())
  }
  if (data.length === 0) return null
  try {
    return { event, data: JSON.parse(data.join('\n')) as unknown }
  } catch {
    return null
  }
}
