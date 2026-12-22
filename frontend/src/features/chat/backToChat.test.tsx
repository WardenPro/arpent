import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { Route, Routes } from 'react-router'
import type { CashflowItem } from '../../api/chats'
import { makeCard, makeEnvirons, makeMessage, renderPage, stubApi } from '../../test/utils'
import { ListingPage } from '../listings/ListingPage'
import { ChatPage } from './ChatPage'

const CHAT = { id: 'c'.repeat(32), title: 'Louer à Thonon', agent_id: null, pending: false }
const LISTINGS = {
  type: 'listings',
  title: 'Locations à Thonon',
  listing_ids: ['a1'],
  filters: { city: 'Thonon' },
  total: 1,
}
function item(label: string, after: number, extra: Partial<CashflowItem> = {}): CashflowItem {
  return {
    label,
    listing_id: null,
    price: 44500,
    monthly: {
      rent: 460,
      rent_collected: 409,
      owner_costs: 74,
      loan_payment: 229,
      cashflow_before_tax: 106,
      income_tax: 135,
      cashflow_after_tax: after,
    },
    annual: { cashflow_before_tax: 1274, cashflow_after_tax: after * 12, income_tax: 1622 },
    owner_costs_detail: {
      property_tax: 460,
      co_ownership: 0,
      insurance: 150,
      management: 0,
      maintenance: 276,
    },
    loan: { amount: 43826, monthly_payment: 229, rate_pct: 3.45, years: 25 },
    yields: { gross_pct: 12.4, net_pct: 8.41, net_after_tax_pct: 5 },
    assumptions: ['Taxe foncière 460 € par an (hypothèse par défaut).'],
    warnings: [],
    ...extra,
  }
}

const CASHFLOW = {
  type: 'cashflow',
  title: 'Cash-flow du F2',
  regime: 'location nue',
  items: [item('F2 du port', 150, { listing_id: 'a1' })],
  assumptions: [],
  warnings: [],
}

/** The conversation and the ad's page, as the app routes them. */
async function open() {
  // No position: the page of an ad draws no map here (see ListingPage.test).
  const card = makeCard('a1', { kind: 'for_rent', lat: null, lng: null })
  const next = makeCard('a2', { kind: 'for_rent', lat: null, lng: null })
  const nearby = [{ id: 'a2', price: 700, rooms: 2, city: 'Publier', dist_m: 900 }]
  stubApi({
    'GET /api/v1/assistant/models': () => ({ body: { models: [], problems: [] } }),
    [`GET /api/v1/chats/${CHAT.id}`]: () => ({
      body: {
        chat: CHAT,
        messages: [
          makeMessage(1, { content: 'À Thonon ?' }),
          makeMessage(2, { role: 'assistant', content: 'Voici.', blocks: [LISTINGS, CASHFLOW] }),
        ],
      },
    }),
    'GET /api/v1/listings/cards': () => ({ body: [card] }),
    '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
    '/api/v1/listings/a1': () => ({ body: { listing: card, rents: { summaries: [], nearby } } }),
    '/api/v1/listings/a2/environs': () => ({ body: makeEnvirons('a2') }),
    '/api/v1/listings/a2': () => ({ body: { listing: next } }),
  })
  const { location } = renderPage(
    <Routes>
      <Route path="/chat/:id" element={<ChatPage />} />
      <Route path="/annonces/:id" element={<ListingPage />} />
    </Routes>,
    { path: `/chat/${CHAT.id}` },
  )
  const picks = within(await screen.findByRole('region', { name: LISTINGS.title }))
  await picks.findByRole('article')
  return { location, picks }
}

async function backToTheConversation(location: { current: string }, ad = 'a1') {
  expect(location.current).toBe(`/annonces/${ad}`)
  await screen.findByRole('heading', { level: 1, name: /Appartement/ })
  expect(screen.queryByRole('link', { name: 'Annonces' })).not.toBeInTheDocument()
  await userEvent.click(screen.getByRole('link', { name: 'Retour à la conversation' }))
  expect(location.current).toBe(`/chat/${CHAT.id}`)
  expect(await screen.findByRole('heading', { name: CHAT.title })).toBeInTheDocument()
}

describe('an ad opened from a conversation goes back to it', () => {
  it('from the assistant’s picks', async () => {
    const { location, picks } = await open()
    await userEvent.click(within(picks.getByRole('article')).getByRole('link'))
    await backToTheConversation(location)
  })

  it('shows the former link on demand, and the new one again', async () => {
    const { location, picks } = await open()
    await userEvent.click(within(picks.getByRole('article')).getByRole('link'))
    await userEvent.click(await screen.findByRole('button', { name: 'Voir l’ancienne version' }))
    expect(screen.queryByRole('link', { name: 'Retour à la conversation' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Annonces' })).toHaveAttribute('href', '/annonces')
    await userEvent.click(screen.getByRole('button', { name: 'Voir la nouvelle version' }))
    expect(screen.getByRole('button', { name: 'Voir l’ancienne version' })).toBeInTheDocument()
    await backToTheConversation(location)
  })

  it('from another ad, reached from the first one', async () => {
    const { location, picks } = await open()
    await userEvent.click(within(picks.getByRole('article')).getByRole('link'))
    await userEvent.click(await screen.findByRole('link', { name: '2 pièces, Publier' }))
    await backToTheConversation(location, 'a2')
  })

  it('from a cash-flow card', async () => {
    const { location } = await open()
    await userEvent.click(screen.getByRole('link', { name: 'F2 du port' }))
    await backToTheConversation(location)
  })

  it('from the split view’s full screen', async () => {
    const { location, picks } = await open()
    await userEvent.click(picks.getByRole('button', { name: 'Comparer' }))
    const panel = within(screen.getByRole('complementary', { name: 'Annonces choisies' }))
    await userEvent.click(within(await panel.findByRole('article')).getByRole('link'))
    // In the panel, the way back is still its list.
    expect(await panel.findByRole('button', { name: 'Annonces' })).toBeInTheDocument()
    await userEvent.click(panel.getByRole('link', { name: 'Ouvrir en plein écran' }))
    await backToTheConversation(location)
  })
})
