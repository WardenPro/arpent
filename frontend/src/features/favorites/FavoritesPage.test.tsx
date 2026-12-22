import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { Favorite, ListingCard } from '../../api/client'
import { holdReplies, makeCard, makeFavorite, renderPage, stubApi } from '../../test/utils'
import { FavoritesPage } from './FavoritesPage'

function show(
  favorites: Favorite[],
  cards: ListingCard[] = favorites.map((f) => makeCard(f.id, { kind: f.kind })),
  path = '/favoris',
) {
  let kept = favorites
  stubApi({
    'GET /api/v1/me/favorites': () => ({ body: kept }),
    'GET /api/v1/listings/cards': () => ({ body: cards }),
    'PATCH /api/v1/me/favorites/*': async (url, req) => {
      const id = url.pathname.split('/').pop()
      const patch = (await req.json()) as Partial<Favorite>
      kept = kept.map((f) => (f.id === id ? { ...f, ...patch } : f))
      return { body: kept.find((f) => f.id === id) }
    },
  })
  return renderPage(<FavoritesPage />, { path, route: '/favoris' })
}

/** The card of an ad, by its link. */
const card = async (id: string) => {
  await screen.findAllByRole('article')
  return screen
    .getAllByRole('article')
    .find((a) => a.querySelector(`a[href="/annonces/${id}"]`)) as HTMLElement
}

const headings = () => screen.queryAllByRole('heading', { level: 2 }).map((h) => h.textContent)

describe('FavoritesPage', () => {
  it('groups the favourites by stage, with what is known of each', async () => {
    show(
      [
        makeFavorite('v1', { stage: 'visit', note: 'Demander les charges' }),
        makeFavorite('a1'),
        makeFavorite('a2'),
      ],
      [
        makeCard('v1', { market: { decote_pct: -4 } as ListingCard['market'] }),
        makeCard('a1', { market: { decote_pct: 12 } as ListingCard['market'] }),
        makeCard('a2'),
      ],
    )
    expect(await screen.findByText('12 % sous le marché')).toBeInTheDocument()
    expect(headings()).toEqual(['À étudier 2', 'Visite 1'])
    const visit = within(await card('v1'))
    expect(visit.getByText('4 % au-dessus du marché')).toBeInTheDocument()
    expect(visit.getByText('Demander les charges')).toBeInTheDocument()
    expect(visit.getByText(/^250\s000\s€$/)).toBeInTheDocument()
    expect(visit.getByText(/4\s000\s€\/m²/)).toBeInTheDocument()
    expect(visit.getByText('La Ciotat (13600)')).toBeInTheDocument()
    expect(within(await card('a2')).getByText('Écart au marché non calculé')).toBeInTheDocument()
  })

  it('shows one stage at a time, held in the address', async () => {
    const { location } = show([makeFavorite('a1'), makeFavorite('v1', { stage: 'visit' })])
    const stages = within(await screen.findByRole('group', { name: 'Étape' }))
    await userEvent.click(stages.getByRole('button', { name: 'Visite 1' }))
    expect(location.current).toBe('/favoris?etape=visit')
    expect(headings()).toEqual(['Visite 1'])
    expect(screen.getByText('1 bien affiché')).toBeInTheDocument()
    await userEvent.click(stages.getByRole('button', { name: 'Compromis 0' }))
    expect(screen.getByText('Aucun bien à cette étape.')).toBeInTheDocument()
    await userEvent.click(stages.getByRole('button', { name: 'Toutes 2' }))
    expect(location.current).toBe('/favoris')
    expect(headings()).toEqual(['À étudier 1', 'Visite 1'])
  })

  it('moves a favourite to its new group and keeps the keyboard on its field', async () => {
    show([makeFavorite('a1'), makeFavorite('v1', { stage: 'visit' })])
    const stage = within(await card('a1')).getByRole('combobox')
    await userEvent.selectOptions(stage, 'Visite')
    await waitFor(() => expect(headings()).toEqual(['Visite 2']))
    expect(within(await card('a1')).getByRole('combobox')).toBe(stage)
    expect(stage).toHaveFocus()
  })

  it('keeps an ad that left the site, marked, with its note', async () => {
    show(
      [
        makeFavorite('gone', { note: 'Dommage' }),
        makeFavorite('lost', { price: 198_000, title: 'T2 avec balcon' }),
      ],
      [makeCard('gone', { removed_at: 1_797_000_000 })],
    )
    expect(await screen.findByText(/^Annonce retirée le 11 déc\. 2026$/)).toBeInTheDocument()
    expect(within(await card('gone')).getByText('Dommage')).toBeInTheDocument()
    const lost = within(await card('lost'))
    expect(lost.getByText(/^Annonce retirée ou introuvable/)).toBeInTheDocument()
    expect(lost.getByText('T2 avec balcon')).toBeInTheDocument()
    expect(lost.getByText(/^198\s000\s€$/)).toBeInTheDocument()
  })

  it('does not call an ad removed before the answer is there, nor when there is none', async () => {
    const held = holdReplies()
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a1')] }),
      'GET /api/v1/listings/cards': held.reply([makeCard('a1')]),
    })
    const { unmount } = renderPage(<FavoritesPage />, { path: '/favoris' })
    await card('a1')
    expect(screen.queryByText(/retirée/)).not.toBeInTheDocument()
    held.release()
    expect(await screen.findByText('Écart au marché non calculé')).toBeInTheDocument()
    unmount()

    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a1')] }),
      'GET /api/v1/listings/cards': () => ({ status: 503, body: { detail: 'indisponible' } }),
    })
    renderPage(<FavoritesPage />, { path: '/favoris' })
    expect(await screen.findByRole('alert')).toHaveTextContent('Les annonces ne se chargent pas')
    expect(screen.queryByText(/retirée/)).not.toBeInTheDocument()
  })

  it('says a price that compares with nothing', async () => {
    show([makeFavorite('a1')], [makeCard('a1', { price_warning: 'Viager' })])
    expect(await screen.findByText('Viager · prix non comparable')).toBeInTheDocument()
  })

  it('chooses two to four ads of one kind to compare, held in the address', async () => {
    const ids = ['a1', 'a2', 'a3', 'a4', 'a5']
    const { location } = show([
      ...ids.map((id) => makeFavorite(id)),
      makeFavorite('r1', { kind: 'for_rent' }),
    ])
    const box = async (id: string) => within(await card(id)).getByRole('checkbox')
    await userEvent.click(await box('a1'))
    const bar = within(screen.getByRole('region', { name: 'Comparaison' }))
    expect(bar.getByRole('status')).toHaveTextContent('1 bien choisi · cochez-en un autre')
    expect(bar.queryByRole('link')).not.toBeInTheDocument()
    expect(await box('r1')).toBeDisabled()
    expect(within(await card('r1')).getByText('(pas avec des ventes)')).toBeInTheDocument()

    await userEvent.click(await box('a2'))
    expect(location.current).toBe('/favoris?choix=a1%2Ca2')
    expect(bar.getByRole('link', { name: 'Comparer' })).toHaveAttribute(
      'href',
      '/favoris/comparer?biens=a1,a2',
    )
    await userEvent.click(await box('a3'))
    await userEvent.click(await box('a4'))
    expect(await box('a5')).toBeDisabled()
    expect(within(await card('a5')).getByText('(4 biens au plus)')).toBeInTheDocument()
    await userEvent.click(await box('a1'))
    expect(await box('a5')).toBeEnabled()
    await userEvent.click(bar.getByRole('button', { name: 'Tout décocher' }))
    expect(location.current).toBe('/favoris')
    expect(screen.queryByRole('region', { name: 'Comparaison' })).not.toBeInTheDocument()
  })

  it('takes from the address only favourites of one kind', async () => {
    show(
      [makeFavorite('a1'), makeFavorite('a2'), makeFavorite('r1', { kind: 'for_rent' })],
      undefined,
      '/favoris?choix=a1,inconnu,r1,a2',
    )
    expect(await screen.findByRole('link', { name: 'Comparer' })).toHaveAttribute(
      'href',
      '/favoris/comparer?biens=a1,a2',
    )
  })

  it('says how to add a first favourite, and when the list does not load', async () => {
    const { unmount } = show([])
    expect(await screen.findByText(/^Aucun favori\./)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'annonce' })).toHaveAttribute('href', '/annonces')
    unmount()
    stubApi({ 'GET /api/v1/me/favorites': () => ({ status: 500, body: {} }) })
    renderPage(<FavoritesPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Les favoris ne se chargent pas.')
  })
})
