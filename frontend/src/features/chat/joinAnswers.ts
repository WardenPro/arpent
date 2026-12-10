import type { ChatMessage } from '../../api/client'

/**
 * One bubble per answer. The server stores an answer as several messages
 * (words, a tool call, more words…), the stream draws it as one: drawn apart,
 * the same answer came in one block, then fell into pieces each with its own
 * time once the page refetched it. The pieces are joined by a paragraph; the
 * bubble keeps the first piece's id (a stable key while more pieces arrive)
 * and takes the last one's time, the tools and cards of all in order.
 */
export function joinAnswers(messages: ChatMessage[]): ChatMessage[] {
  const out: ChatMessage[] = []
  for (const m of messages) {
    const prev = out[out.length - 1]
    if (m.role !== 'assistant' || prev?.role !== 'assistant') {
      out.push(m)
      continue
    }
    out[out.length - 1] = {
      ...m,
      id: prev.id,
      content: [prev.content, m.content].filter((t) => t.trim()).join('\n\n'),
      tools: [...prev.tools, ...m.tools],
      blocks: [...prev.blocks, ...m.blocks],
      stopped: prev.stopped || m.stopped,
    }
  }
  return out
}
