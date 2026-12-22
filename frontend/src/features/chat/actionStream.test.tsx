import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import type { ActionBlock } from '../../api/chats'
import type { ChatMessage } from '../../api/client'
import { FavoriteButton } from '../listings/FavoriteButton'
import { makeCard, makeMessage, renderPage, stubApi } from '../../test/utils'
import { ChatPage } from './ChatPage'

const CHAT = {
  id: 'c'.repeat(32),
  title: 'Mer',
  model: null,
  created_at: 1,
  updated_at: 1,
}
const LISTING = {
  id: 'ad1',
  title: 'T3',
  price: 1,
  kind: 'for_sale' as const,
  image: null,
  city: null,
}
const BLOCK: ActionBlock = { type: 'action', action: 'add_favorite', done: true, listing: LISTING }

it('a favourite added in the chat shows on the rest of the page without a reload', async () => {
  let stored: ChatMessage[] = []
  let favorites: unknown[] = []
  stubApi({
    'GET /api/v1/assistant/models': () => ({ body: { models: [], problems: [] } }),
    'GET /api/v1/me/favorites': () => ({ body: favorites }),
    [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
    [`POST /api/v1/chats/${CHAT.id}/messages`]: () => {
      favorites = [LISTING]
      stored = [
        makeMessage(1, { content: 'Ajoute-la aux favoris' }),
        makeMessage(2, { role: 'assistant', content: 'C’est fait.', blocks: [BLOCK] }),
      ]
      return {
        sse: [
          ['ui_block', BLOCK],
          ['done', { text: 'C’est fait.' }],
        ],
      }
    },
  })
  renderPage(
    <>
      <FavoriteButton card={makeCard('ad1')} />
      <ChatPage />
    </>,
    { path: `/chat/${CHAT.id}`, route: '/chat/:id' },
  )
  expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toBeVisible()
  await userEvent.type(
    await screen.findByLabelText('Votre message'),
    'Ajoute-la aux favoris{Enter}',
  )
  expect(await screen.findByRole('status')).toHaveTextContent('Ajoutée à vos favoris')
  expect(await screen.findByRole('button', { name: 'Retirer des favoris' })).toBeVisible()
  // The card's undo empties the heart too.
  await waitFor(() => expect(screen.getByRole('button', { name: 'Annuler' })).toBeEnabled())
  favorites = []
  await userEvent.click(screen.getByRole('button', { name: 'Annuler' }))
  expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toBeVisible()
})
