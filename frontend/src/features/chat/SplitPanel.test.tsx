import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ListingsBlock } from '../../api/chats'
import { makeCard, makeEnvirons, makePage, renderPage, stubApi } from '../../test/utils'
import { SplitPanel } from './SplitPanel'

const BLOCK = {
  type: 'listings' as const,
  title: 'Annonces à Nancy',
  listing_ids: ['a1', 'lbc:2'],
  filters: { city: 'Nancy' },
  total: 12,
}

// No position: the page of an ad draws no map here (see ListingPage.test).
const card = (id: string) => makeCard(id, { city: 'Nancy', lat: null, lng: null })

async function open(block: ListingsBlock = BLOCK) {
  stubApi({
    'GET /api/v1/listings/cards': () => ({ body: [card('a1'), card('lbc:2')] }),
    'GET /api/v1/listings': () => ({ body: makePage([card('s1')], { total: 1 }) }),
    '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
    '/api/v1/listings/a1': () => ({ body: { listing: card('a1') } }),
    '/api/v1/listings/lbc%3A2/environs': () => ({ body: makeEnvirons('lbc:2') }),
    '/api/v1/listings/lbc%3A2': () => ({ body: { listing: card('lbc:2') } }),
  })
  const onClose = vi.fn()
  const utils = renderPage(<SplitPanel block={block} onClose={onClose} />, {
    path: '/chat/c1',
    route: '/chat/:id',
  })
  const panel = within(screen.getByRole('complementary', { name: 'Annonces choisies' }))
  await waitFor(() => expect(panel.getAllByRole('article')).toHaveLength(2))
  const link = (id: string) =>
    panel.getAllByRole('link').find((l) => l.getAttribute('href') === `/annonces/${id}`)!
  const fullScreen = () => panel.getByRole('link', { name: 'Ouvrir en plein écran' })
  const list = () =>
    panel.getByRole('heading', { name: 'Explorer les annonces' }).closest('.absolute')!
  return { ...utils, panel, link, fullScreen, list }
}

describe('SplitPanel', () => {
  it('opens an ad in the panel, beside the conversation, and comes back to the list', async () => {
    const { panel, link, fullScreen, list, location } = await open()
    expect(fullScreen()).toHaveAttribute('href', '/annonces?city=Nancy')
    expect(list()).toHaveProperty(
      'className',
      'absolute inset-0 overflow-y-auto px-4 py-5 sm:px-6 ',
    )
    await userEvent.click(link('a1'))
    expect(await panel.findByRole('heading', { level: 1 })).toHaveTextContent('Appartement')
    // Under the panel's own bar: no room kept for the phone's menu button.
    expect(panel.getByRole('heading', { level: 1 }).closest('article')!.className).toMatch(
      / pb-6 pt-5$/,
    )
    // The conversation's page is still the one shown.
    expect(location.current).toBe('/chat/c1')
    expect(fullScreen()).toHaveAttribute('href', '/annonces/a1')
    // The list waits underneath, as it was.
    expect(list()).toHaveProperty(
      'className',
      'absolute inset-0 overflow-y-auto px-4 py-5 sm:px-6 invisible',
    )
    expect(panel.getAllByRole('article', { hidden: true }).length).toBeGreaterThanOrEqual(2)
    // In the panel, no link home: « ← Annonces » is a button back to the list.
    expect(panel.queryByRole('link', { name: 'Annonces' })).not.toBeInTheDocument()
    expect(panel.queryByRole('link', { name: 'Arpent, accueil' })).not.toBeInTheDocument()
    await userEvent.click(panel.getByRole('button', { name: 'Annonces' }))
    expect(panel.queryByRole('heading', { level: 1 })).not.toBeInTheDocument()
    expect(list()).not.toHaveClass('invisible')
    expect(fullScreen()).toHaveAttribute('href', '/annonces?city=Nancy')
    expect(location.current).toBe('/chat/c1')
  })

  it('opens an ad whose id needs escaping, and links to its own page', async () => {
    const { panel, link, fullScreen } = await open()
    await userEvent.click(link('lbc%3A2'))
    expect(await panel.findByRole('heading', { level: 1 })).toBeInTheDocument()
    expect(fullScreen()).toHaveAttribute('href', '/annonces/lbc%3A2')
  })

  it('keeps « ← Annonces » while the ad loads or cannot be found', async () => {
    const { panel, link } = await open()
    stubApi({
      '/api/v1/listings/lbc%3A2': () => new Promise<never>(() => {}),
      '/api/v1/listings/a1': () => ({ status: 404, body: { detail: 'x' } }),
    })
    await userEvent.click(link('lbc%3A2'))
    expect(panel.getByRole('status', { name: 'Chargement de l’annonce' })).toBeInTheDocument()
    await userEvent.click(panel.getByRole('button', { name: 'Annonces' }))
    expect(panel.queryByRole('status', { name: 'Chargement de l’annonce' })).not.toBeInTheDocument()
    await userEvent.click(link('a1'))
    expect(await panel.findByRole('heading', { name: 'Annonce introuvable' })).toBeInTheDocument()
    await userEvent.click(panel.getByRole('button', { name: 'Annonces' }))
    expect(panel.queryByRole('heading', { name: 'Annonce introuvable' })).not.toBeInTheDocument()
  })

  it.each([
    ['Ctrl', { ctrlKey: true }],
    ['Cmd', { metaKey: true }],
    ['Maj', { shiftKey: true }],
    ['Alt', { altKey: true }],
  ])('leaves a click with %s to the browser: a new tab, not the panel', async (_name, init) => {
    const { panel, link, list } = await open()
    // Not prevented: the browser still gets to open its tab (jsdom cannot, and says so).
    expect(fireEvent.click(link('a1'), init)).toBe(true)
    expect(list()).not.toHaveClass('invisible')
    expect(panel.queryByRole('status', { name: 'Chargement de l’annonce' })).not.toBeInTheDocument()
  })

  it('links to the whole explorer when the picks came from no search', async () => {
    const { fullScreen } = await open({ ...BLOCK, filters: undefined })
    expect(fullScreen()).toHaveAttribute('href', '/annonces')
  })

  it('sorts the filters and encodes them once, keeping zero and omitting empty values', async () => {
    const filters = { q: 'T2 + jardin ?', city: 'La Ciotat', price_min: 0, near: null, brand: '' }
    const { fullScreen } = await open({ ...BLOCK, filters })
    expect(fullScreen()).toHaveAttribute(
      'href',
      '/annonces?city=La+Ciotat&price_min=0&q=T2+%2B+jardin+%3F',
    )
  })

  it('leaves the rest of the explorer alone: a click elsewhere opens nothing', async () => {
    const { panel, list } = await open()
    // The click stays the button's own: not cancelled on its way down.
    expect(fireEvent.click(panel.getByRole('button', { name: 'Voir toutes les annonces' }))).toBe(
      true,
    )
    expect(panel.getByText('Toutes les annonces de sa recherche')).toBeInTheDocument()
    expect(list()).not.toHaveClass('invisible')
  })
})
