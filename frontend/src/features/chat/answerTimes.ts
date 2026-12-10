import type { ChatMessage } from '../../api/client'

/** How long each answer took, from its question to its last message: an answer
 * can be several messages (words, a tool call, more words), and only the last
 * one says how long the whole took. `writing`: the last answer is not done. */
export function answerTimes(messages: ChatMessage[], writing = false): Map<number, number> {
  const took = new Map<number, number>()
  let asked: number | null = null
  messages.forEach((m, i) => {
    if (m.role === 'user') {
      asked = m.created_at
      return
    }
    const next = messages[i + 1]
    const last = next ? next.role === 'user' : !writing
    if (last && asked !== null) took.set(m.id, Math.max(0, m.created_at - asked))
  })
  return took
}
