import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { ChatMessage } from '../../api/client'
import { Messages, MessagesSkeleton } from './Messages'
import type { LiveAnswer } from './useChatStream'

const LIVE: LiveAnswer = {
  question: 'Budget ?',
  documents: [],
  baseline: 0,
  finished: true,
  started: 0,
  text: 'Votre budget',
  tools: [],
  blocks: [],
  error: null,
}
const STORED: ChatMessage[] = [
  { id: 1, role: 'user', content: 'Budget ?', tools: [], blocks: [], documents: [], created_at: 1 },
  {
    id: 2,
    role: 'assistant',
    content: 'Votre budget',
    tools: [],
    blocks: [],
    documents: [],
    created_at: 2,
  },
]

function draw(messages: ChatMessage[], live: LiveAnswer) {
  render(
    <MemoryRouter>
      <Messages messages={messages} live={live} onOpenRight={vi.fn()} />
    </MemoryRouter>,
  )
}

describe('Messages', () => {
  it('draws the live turn until its stored copy arrives, never both', () => {
    draw(STORED, LIVE)
    expect(screen.getAllByText('Budget ?')).toHaveLength(1)
    expect(screen.getAllByText('Votre budget')).toHaveLength(1)
  })

  it('keeps streaming when a fetch mid-stream brings the question alone', () => {
    draw(STORED.slice(0, 1), { ...LIVE, finished: false })
    expect(screen.getAllByText('Budget ?')).toHaveLength(1)
    expect(screen.getByText('Votre budget')).toBeInTheDocument()
  })

  it('keeps the live answer if the refetch after the stream missed it', () => {
    draw(STORED.slice(0, 1), LIVE)
    expect(screen.getByText('Votre budget')).toBeInTheDocument()
  })

  it('keeps a failure visible once the question is stored', () => {
    draw(STORED.slice(0, 1), { ...LIVE, text: '', error: 'le fournisseur a répondu 401' })
    expect(screen.getAllByText('Budget ?')).toHaveLength(1)
    expect(screen.getByRole('alert')).toHaveTextContent('401')
  })

  it('draws a few bubbles while a stored conversation loads', () => {
    render(<MessagesSkeleton />)
    expect(screen.getByRole('status', { name: 'Chargement de la conversation…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
  })
})
