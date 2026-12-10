import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ListingsBlock } from '../../api/chats'
import { makeCard, renderPage, stubApi } from '../../test/utils'
import { ListingsBlockView } from './ListingsBlockView'

const BLOCK: ListingsBlock = {
  type: 'listings',
  title: 'Immeubles sous le plafond',
  listing_ids: ['b1', 'b2', 'b3'],
  filters: {},
  total: 3,
}

function deck(cards = ['b1', 'b2', 'b3'].map((id) => makeCard(id, { city: `Ville ${id}` }))) {
  stubApi({ 'GET /api/v1/listings/cards': () => ({ body: cards }) })
  const onOpenRight = vi.fn()
  renderPage(<ListingsBlockView block={BLOCK} onOpenRight={onOpenRight} />)
  return { region: screen.getByRole('region', { name: BLOCK.title }), onOpenRight }
}

/** The card one can read: the others are stacked behind it, hidden from assistive tech. */
async function topCard(region: HTMLElement) {
  const [card, ...others] = await within(region).findAllByRole('article')
  expect(others).toEqual([])
  if (!card) throw new Error('no card on top')
  return card
}

describe('ListingsBlockView', () => {
  it('stacks the ads, the best one on top, and brings the next one forward', async () => {
    const { region } = deck()
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()
    expect(within(region).getByText('Le meilleur choix')).toBeInTheDocument()
    expect(within(region).getByText('Annonce 1 sur 3')).toBeInTheDocument()
    expect(within(region).getByRole('button', { name: 'Annonce précédente' })).toBeDisabled()

    await userEvent.click(within(region).getByRole('button', { name: 'Annonce suivante' }))
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    expect(within(region).queryByText('Le meilleur choix')).toBeNull()
    expect(within(region).getByText('Annonce 2 sur 3')).toBeInTheDocument()

    await userEvent.click(within(region).getByRole('button', { name: 'Annonce suivante' }))
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
    expect(within(region).getByRole('button', { name: 'Annonce suivante' })).toBeDisabled()
  })

  it('shows the next ad in the strip below the top card, and nothing after the last', async () => {
    const { region } = deck()
    await topCard(region)
    const peek = () => within(region).queryByTestId('deck-peek')
    expect(peek()).toHaveTextContent(/Ville b2/)
    expect(within(region).getAllByTestId('deck-peek')).toHaveLength(1)

    await userEvent.click(within(region).getByRole('button', { name: 'Annonce suivante' }))
    expect(peek()).toHaveTextContent(/Ville b3/)
    await userEvent.click(within(region).getByRole('button', { name: 'Annonce suivante' }))
    expect(peek()).toBeNull()
  })

  it('answers the arrow keys, a swipe and a sideways scroll', async () => {
    const { region } = deck()
    await topCard(region)
    const stack = within(region).getByRole('group', { name: /la meilleure en premier/ })
    stack.focus()
    await userEvent.keyboard('{ArrowRight}')
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    await userEvent.keyboard('{ArrowLeft}')
    expect(within(await topCard(region)).getByText(/Ville b1/)).toBeInTheDocument()

    fireEvent.pointerDown(stack, { clientX: 300 })
    fireEvent.pointerUp(stack, { clientX: 200 })
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
    fireEvent.pointerDown(stack, { clientX: 200 })
    fireEvent.pointerUp(stack, { clientX: 190 }) // a tap, not a swipe
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()

    fireEvent.wheel(stack, { deltaX: 80, deltaY: 5 })
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
    fireEvent.wheel(stack, { deltaX: 0, deltaY: 120 }) // scrolling the chat goes on
    expect(within(await topCard(region)).getByText(/Ville b3/)).toBeInTheDocument()
  })

  it('lays every ad out at once with « Tout afficher », and stacks them back', async () => {
    const { region } = deck()
    await topCard(region)
    await userEvent.click(within(region).getByRole('button', { name: 'Annonce suivante' }))

    const spread = within(region).getByRole('button', { name: 'Tout afficher' })
    expect(spread).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(spread)
    const list = within(region).getByRole('list', { name: /la meilleure en premier/ })
    const items = within(list).getAllByRole('listitem')
    expect(items.map((li) => within(li).getByRole('article').textContent)).toEqual([
      expect.stringMatching(/Ville b1/),
      expect.stringMatching(/Ville b2/),
      expect.stringMatching(/Ville b3/),
    ])
    expect(within(region).queryByRole('button', { name: 'Annonce suivante' })).toBeNull()
    expect(within(region).queryByText('Annonce 2 sur 3')).toBeNull()

    const stack = within(region).getByRole('button', { name: 'Empiler' })
    expect(stack).toHaveAttribute('aria-expanded', 'true')
    expect(stack).toHaveAttribute('aria-controls', list.id)
    await userEvent.click(stack)
    expect(within(region).queryByRole('list')).toBeNull()
    expect(within(await topCard(region)).getByText(/Ville b2/)).toBeInTheDocument()
  })

  it('a single ad is a card without arrows, and the ways out stay', async () => {
    const { region, onOpenRight } = deck([makeCard('b1')])
    await topCard(region)
    expect(within(region).queryByRole('button', { name: 'Annonce suivante' })).toBeNull()
    expect(within(region).queryByRole('button', { name: 'Tout afficher' })).toBeNull()
    expect(within(region).getByRole('link', { name: 'Voir les 3 annonces' })).toHaveAttribute(
      'href',
      '/annonces',
    )
    await userEvent.click(within(region).getByRole('button', { name: /Ouvrir à droite/ }))
    expect(onOpenRight).toHaveBeenCalledWith(BLOCK)
  })
})
