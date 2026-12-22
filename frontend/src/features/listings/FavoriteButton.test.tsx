import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { expect, it } from 'vitest'
import { useTrackFavorite } from '../../api/account'
import type { Favorite } from '../../api/client'
import { makeCard, makeFavorite, renderPage, sent, stubApi } from '../../test/utils'
import { FavoriteButton } from './FavoriteButton'

const REMOVED = 'DELETE /api/v1/me/favorites/a1'

function heart(extra: Partial<Favorite> = {}) {
  let favorites = [makeFavorite('a1', extra)]
  return stubApi({
    'GET /api/v1/me/favorites': () => ({ body: favorites }),
    [REMOVED]: () => {
      favorites = []
      return { status: 204 }
    },
  })
}

const press = async () =>
  userEvent.click(await screen.findByRole('button', { name: 'Retirer des favoris' }))

it('removes at once a favourite with nothing written on it, whatever its stage', async () => {
  const spy = heart({ stage: 'visit' })
  renderPage(<FavoriteButton card={makeCard('a1')} />)
  await press()
  expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toBeInTheDocument()
  expect(sent(spy)).toContain(REMOVED)
})

it.each([{ note: 'vue mer' }, { visit_at: 1_800_000_000 }, { offer_amount: 200_000 }])(
  'asks before deleting %o',
  async (written) => {
    const spy = heart(written)
    renderPage(<FavoriteButton card={makeCard('a1')} />)
    await press()
    const ask = () => screen.getByRole('dialog', { name: 'Retirer ce favori ?' })
    expect(ask()).toHaveTextContent('sera supprimé')
    await userEvent.click(within(ask()).getByRole('button', { name: 'Garder' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(sent(spy)).not.toContain(REMOVED)

    await press()
    await userEvent.click(within(ask()).getByRole('button', { name: 'Retirer et supprimer' }))
    await waitFor(() => expect(sent(spy)).toContain(REMOVED))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  },
)

it('is lit on a favourite only, and tells one ad from another', async () => {
  heart()
  renderPage(
    <>
      <FavoriteButton card={makeCard('a1')} />
      <FavoriteButton card={makeCard('a2')} />
    </>,
  )
  const on = await screen.findByRole('button', { name: 'Retirer des favoris' })
  const off = screen.getByRole('button', { name: 'Ajouter aux favoris' })
  expect(on.querySelector('svg')).toHaveClass('fill-accent')
  expect(off.querySelector('svg')).not.toHaveClass('fill-accent')
})

it('keeps the favourite when the question is closed without an answer', async () => {
  const spy = heart({ note: 'vue mer' })
  renderPage(<FavoriteButton card={makeCard('a1')} />)
  await press()
  await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(sent(spy)).not.toContain(REMOVED)
})

/** Writes a note on `a1` that never reaches the server. */
function Typing() {
  const track = useTrackFavorite('a1')
  return <button onClick={() => track.mutate({ note: 'à peine écrite' })}>Écrire</button>
}

it('asks too while a note is still on its way to the server', async () => {
  const spy = stubApi({
    'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a1')] }),
    'PATCH /api/v1/me/favorites/a1': () => new Promise(() => {}),
  })
  renderPage(
    <>
      <Typing />
      <FavoriteButton card={makeCard('a1')} />
    </>,
  )
  await screen.findByRole('button', { name: 'Retirer des favoris' })
  await userEvent.click(screen.getByRole('button', { name: 'Écrire' }))
  await press()
  expect(screen.getByRole('dialog', { name: 'Retirer ce favori ?' })).toBeInTheDocument()
  expect(sent(spy)).not.toContain(REMOVED)
})

it('does not ask because of a note on its way for another ad, but waits for it', async () => {
  const spy = stubApi({
    'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a2')] }),
    'PATCH /api/v1/me/favorites/a1': () => new Promise(() => {}),
  })
  renderPage(
    <>
      <Typing />
      <FavoriteButton card={makeCard('a2')} />
    </>,
  )
  await screen.findByRole('button', { name: 'Retirer des favoris' })
  await userEvent.click(screen.getByRole('button', { name: 'Écrire' }))
  await press()
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toBeInTheDocument()
  // The writes go one at a time, in the order they were made.
  expect(sent(spy)).not.toContain('DELETE /api/v1/me/favorites/a2')
})
