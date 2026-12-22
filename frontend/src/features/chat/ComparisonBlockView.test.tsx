import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ComparisonBlock } from '../../api/chats'
import type { ChatMessage, Favorite, ListingCard } from '../../api/client'
import {
  holdReplies,
  makeCard,
  makeFavorite,
  makeMessage,
  renderPage,
  stubApi,
} from '../../test/utils'
import { ListingChat } from '../listings/opener'
import { ComparisonBlockView } from './ComparisonBlockView'
import { Messages } from './Messages'

type Handlers = Parameters<typeof stubApi>[0]

const BLOCK: ComparisonBlock = {
  type: 'comparison',
  kind: 'for_sale',
  listing_ids: ['a1', 'a2', 'a3'],
}

/** The block in a conversation: the ads the site has now, and the reader's favourites. */
function show(
  cards: ListingCard[],
  favorites: Favorite[] = [],
  block = BLOCK,
  more: Handlers = {},
) {
  stubApi({
    'GET /api/v1/me/favorites': () => ({ body: favorites }),
    '/api/v1/listings/cards': (url) => ({
      body: cards.filter((c) => url.searchParams.getAll('ids').includes(c.id)),
    }),
    ...more,
  })
  return renderPage(
    <ListingChat.Provider value="c1">
      <ComparisonBlockView block={block} />
    </ListingChat.Provider>,
  )
}

const SALES = ['a1', 'a2', 'a3'].map((id, i) => makeCard(id, { price: 200_000 + i * 10_000 }))

describe('ComparisonBlockView', () => {
  it('shows the table of the comparison page, without the lines of a favourite', async () => {
    const { location } = show(SALES)
    expect(screen.getByLabelText('Chargement du comparatif…')).toBeInTheDocument()
    const table = await screen.findByRole('table')
    expect(screen.getByRole('heading', { name: '3 ventes comparées' })).toBeInTheDocument()
    expect(within(table).getAllByRole('columnheader')).toHaveLength(3)
    // Every ad is there: nothing is said to be missing.
    expect(screen.queryByText(/sur le site/)).not.toBeInTheDocument()
    const price = within(table).getByRole('rowheader', { name: 'Prix' }).closest('tr')!
    expect(within(price).getAllByRole('cell')[0]).toHaveTextContent(/^200\s000\s€\s?Le plus bas$/)
    for (const name of ['Étape', 'Visite', 'Votre offre', 'Votre note'])
      expect(screen.queryByRole('rowheader', { name })).not.toBeInTheDocument()
    // What was said is said: no ad is taken out of an answer.
    expect(screen.queryByRole('link', { name: /^Ne plus comparer/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'Ouvrir la comparaison' }))
    expect(location.current).toBe('/favoris/comparer?biens=a1,a2,a3')
    expect(location.state).toEqual({ chat: 'c1' })
  })

  it('shows what the reader wrote on the one they kept, and on it alone', async () => {
    show(SALES, [makeFavorite('a2', { note: 'Demander les charges' })])
    const note = (await screen.findByRole('rowheader', { name: 'Votre note' })).closest('tr')!
    const cells = within(note).getAllByRole('cell')
    expect(cells.map((c) => c.textContent)).toEqual([
      'Pas dans vos favoris',
      'Demander les charges',
      'Pas dans vos favoris',
    ])
  })

  it('opens an ad with the way back to the conversation', async () => {
    const { location } = show(SALES)
    await userEvent.click((await screen.findAllByRole('link', { name: /^Appartement/ }))[0]!)
    expect(location.current).toBe('/annonces/a1')
    expect(location.state).toEqual({ chat: 'c1' })
  })

  it('names rentals as such', async () => {
    show(
      SALES.map((c) => ({ ...c, kind: 'for_rent' as const })),
      [],
      { ...BLOCK, kind: 'for_rent' },
    )
    expect(await screen.findByRole('rowheader', { name: 'Loyer' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '3 locations comparées' })).toBeInTheDocument()
  })

  it('goes on without an ad that left the site, and says so', async () => {
    show(SALES.slice(1))
    expect(await screen.findByText(/^1 annonce n’est plus sur le site\.$/)).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
    expect(screen.getByRole('link', { name: 'Ouvrir la comparaison' })).toHaveAttribute(
      'href',
      '/favoris/comparer?biens=a2,a3',
    )
  })

  it('has nothing left to compare when one remains', async () => {
    show(SALES.slice(2))
    expect(
      await screen.findByText(
        /^2 annonces ne sont plus sur le site : il n’y a plus rien à comparer\.$/,
      ),
    ).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('waits for every answer before it says an ad is missing', async () => {
    const { reply, release } = holdReplies()
    show(SALES, [makeFavorite('a2')], BLOCK, { '/api/v1/listings/cards': reply(SALES) })
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([r]) => (r as Request).url.includes('/cards'))).toBe(
        true,
      ),
    )
    expect(screen.getByLabelText('Chargement du comparatif…')).toBeInTheDocument()
    expect(screen.queryByText(/sur le site/)).not.toBeInTheDocument()
    release()
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('is drawn in the answer that holds it', async () => {
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [] }),
      '/api/v1/listings/cards': () => ({ body: SALES }),
    })
    const answer = makeMessage(2, {
      role: 'assistant',
      content: 'Mon avis',
      blocks: [BLOCK] as unknown as ChatMessage['blocks'],
    })
    renderPage(<Messages messages={[answer]} live={null} onOpenRight={vi.fn()} />)
    expect(screen.getByRole('heading', { name: '3 ventes comparées' })).toBeInTheDocument()
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('tries again when the ads did not load', async () => {
    let down = true
    show(SALES, [], BLOCK, {
      '/api/v1/listings/cards': () =>
        down ? { status: 503, body: { detail: 'indisponible' } } : { body: SALES },
    })
    expect(await screen.findByRole('alert')).toHaveTextContent('Le comparatif ne se charge pas.')
    down = false
    await userEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findByRole('table')).toBeInTheDocument()
  })

  it('keeps the table when a refresh fails', async () => {
    let down = false
    const { client } = show(SALES, [], BLOCK, {
      '/api/v1/listings/cards': () =>
        down ? { status: 503, body: { detail: 'indisponible' } } : { body: SALES },
    })
    await screen.findByRole('table')
    down = true
    await act(async () => {
      await client.refetchQueries()
      // The page hears of the failure a tick later.
      await new Promise((resolve) => setTimeout(resolve))
    })
    expect(screen.getByRole('table')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })
})
