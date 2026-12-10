import { describe, expect, it } from 'vitest'
import { reduce, type LiveAnswer } from './useChatStream'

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
