import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'
import { makeAgent, ME, renderPage, sent, stubApi } from '../../test/utils'
import { HomePage } from './HomePage'

const CHAT = {
  id: 'c'.repeat(32),
  title: 'Budget à Nancy',
  created_at: 1,
  updated_at: 1_765_000_000,
}

describe('HomePage', () => {
  it('shows where to pick up: chats, news, searches, agents', async () => {
    stubApi({
      'GET /api/v1/chats': () => ({ body: [CHAT] }),
      'GET /api/v1/me/searches': () => ({
        body: [{ id: 's1', name: 'Vue mer', query: 'city=La+Ciotat', created_at: 1 }],
      }),
      'GET /api/v1/notifications': () => ({
        body: {
          unread: 1,
          items: [
            {
              id: 1,
              kind: 'price_drop',
              listing_id: 'ad1',
              title: 'Maison à saisir',
              detail: '−10 % : 200 000 € → 180 000 € · Nancy',
              search_id: 's1',
              search_name: 'Nancy',
              created_at: 1,
              read: false,
            },
          ],
        },
      }),
      'GET /api/v1/agents': () => ({ body: [makeAgent('a1', { name: 'Le Conseiller budget' })] }),
    })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByRole('link', { name: /Budget à Nancy/ })).toHaveAttribute(
      'href',
      `/chat/${CHAT.id}`,
    )
    expect(await screen.findByRole('link', { name: /Maison à saisir/ })).toHaveAttribute(
      'href',
      '/annonces/ad1',
    )
    expect(screen.getByText('−10 % : 200 000 € → 180 000 €')).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Vue mer' })).toHaveAttribute(
      'href',
      '/annonces?city=La+Ciotat',
    )
    expect(await screen.findByRole('link', { name: /Le Conseiller budget/ })).toHaveAttribute(
      'href',
      `/chat?agent=${'a1'.padEnd(32, '0')}`,
    )
  })

  it('starts a conversation from the question box', async () => {
    const spy = stubApi({
      'GET /api/v1/chats': () => ({ body: [] }),
      'POST /api/v1/chats': () => ({ status: 201, body: CHAT }),
    })
    renderPage(
      <Routes>
        <Route path="/" element={<HomePage me={ME} />} />
        <Route path="/chat/:id" element={<p>conversation ouverte</p>} />
      </Routes>,
    )
    expect(await screen.findByText('Aucune conversation pour l’instant.')).toBeInTheDocument()
    const ask = screen.getByRole('button', { name: 'Demander à l’assistant' })
    expect(ask).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Votre question'), 'Mon budget ?{Enter}')
    expect(await screen.findByText('conversation ouverte')).toBeInTheDocument()
    await waitFor(() => expect(sent(spy)).toContain('POST /api/v1/chats'))
  })
})
