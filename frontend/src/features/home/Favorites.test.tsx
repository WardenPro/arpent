import { screen } from '@testing-library/react'
import { expect, it } from 'vitest'
import { makeCard, makeFavorite, renderPage, stubApi } from '../../test/utils'
import { Favorites } from './Favorites'

const follow = () => screen.queryByRole('link', { name: 'Suivre et comparer' })

it('leads to the page that follows the favourites once there is one', async () => {
  stubApi({
    'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a1')] }),
    'GET /api/v1/listings/cards': () => ({ body: [makeCard('a1')] }),
  })
  const { unmount } = renderPage(<Favorites />)
  expect(await screen.findByRole('article')).toBeInTheDocument()
  expect(follow()).toHaveAttribute('href', '/favoris')
  unmount()

  stubApi()
  renderPage(<Favorites />)
  expect(await screen.findByText(/^Aucun favori\./)).toBeInTheDocument()
  expect(follow()).not.toBeInTheDocument()
})
