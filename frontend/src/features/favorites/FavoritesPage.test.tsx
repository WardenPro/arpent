import { configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactNode } from 'react'
import { useNavigate } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import type { Favorite, ListingCard } from '../../api/client'
import { holdReplies, makeCard, makeFavorite, renderPage, sent, stubApi } from '../../test/utils'
import { FavoriteButton } from '../listings/FavoriteButton'
import { FavoritesPage } from './FavoritesPage'

// The page waits for several answers and is long to query: a second is short on a busy machine.
configure({ asyncUtilTimeout: 3000 })

function show(
  favorites: Favorite[],
  cards: ListingCard[] = favorites.map((f) => makeCard(f.id, { kind: f.kind })),
  path = '/favoris',
  beside: ReactNode = null,
) {
  let kept = favorites
  const api = stubApi({
    'GET /api/v1/me/favorites': () => ({ body: kept }),
    'GET /api/v1/listings/cards': () => ({ body: cards }),
    'PATCH /api/v1/me/favorites/*': async (url, req) => {
      const id = url.pathname.split('/').pop()
      const patch = (await req.json()) as Partial<Favorite>
      kept = kept.map((f) => (f.id === id ? { ...f, ...patch } : f))
      return { body: kept.find((f) => f.id === id) }
    },
  })
  const ui = (
    <>
      {beside}
      <FavoritesPage />
    </>
  )
  return { ...renderPage(ui, { path, route: '/favoris' }), api }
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
    const { api } = show(
      [
        makeFavorite('v1', { stage: 'visit', note: 'Demander les charges' }),
        makeFavorite('a1'),
        makeFavorite('a2'),
        makeFavorite('a3'),
      ],
      [
        makeCard('v1', { market: { decote_pct: -4 } as ListingCard['market'] }),
        makeCard('a1', { market: { decote_pct: 12 } as ListingCard['market'] }),
        makeCard('a2'),
        makeCard('a3', { market: { decote_pct: 0 } as ListingCard['market'] }),
      ],
    )
    // Only a price under the market is good news.
    expect(await screen.findByText('12 % sous le marché')).toHaveClass('text-success-fg')
    expect(screen.getByText('4 % au-dessus du marché')).toHaveClass('text-muted')
    expect(screen.getByText('Au prix du marché')).toHaveClass('text-muted')
    expect(sent(api)).toContain('GET /api/v1/listings/cards?ids=v1&ids=a1&ids=a2&ids=a3')
    expect(headings()).toEqual(['À étudier 3', 'Visite 1'])
    expect(screen.getByText('4 biens affichés')).toBeInTheDocument()
    expect(screen.queryByText('Aucun bien à cette étape.')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    const visit = within(await card('v1'))
    // The ad says more than the title kept with the heart; one stop for the keyboard, not two.
    const [photo, name] = visit.getAllByRole('link', { hidden: true })
    expect(name).toHaveTextContent('Appartement, 3 pièces, 63 m²')
    expect(photo).toHaveAttribute('tabindex', '-1')
    expect(visit.getByText('Demander les charges')).toBeInTheDocument()
    expect(visit.getByText(/^250\s000\s€$/)).toBeInTheDocument()
    expect(visit.getByText(/4\s000\s€\/m²/)).toBeInTheDocument()
    expect(visit.getByText('La Ciotat (13600)')).toBeInTheDocument()
    expect(within(await card('a2')).getByText('Écart au marché non calculé')).toBeInTheDocument()
  })

  it('gives a rental its rent alone: no price per m², no gap to the market', async () => {
    show([makeFavorite('r1', { kind: 'for_rent' })], [makeCard('r1', { kind: 'for_rent' })])
    expect(await screen.findByText('Appartement, 3 pièces, 63 m²')).toBeInTheDocument()
    expect(screen.queryByText(/€\/m²/)).not.toBeInTheDocument()
    expect(screen.queryByText(/marché/)).not.toBeInTheDocument()
  })

  it('shows one stage at a time, held in the address', async () => {
    const { container, location } = show([
      makeFavorite('a1'),
      makeFavorite('v1', { stage: 'visit' }),
    ])
    const stages = within(await screen.findByRole('group', { name: 'Étape' }))
    const pressed = () => stages.getAllByRole('button', { pressed: true }).map((b) => b.textContent)
    expect(pressed()).toEqual(['Tous 2'])
    await userEvent.click(stages.getByRole('button', { name: 'Visite 1' }))
    expect(pressed()).toEqual(['Visite 1'])
    expect(location.current).toBe('/favoris?etape=visit')
    expect(headings()).toEqual(['Visite 1'])
    expect(screen.getByText('1 bien affiché')).toBeInTheDocument()
    await userEvent.click(stages.getByRole('button', { name: 'Compromis 0' }))
    // Said, and nothing drawn under it.
    expect(container).toHaveTextContent(/Aucun bien à cette étape\.$/)
    await userEvent.click(stages.getByRole('button', { name: 'Tous 2' }))
    expect(location.current).toBe('/favoris')
    expect(headings()).toEqual(['À étudier 1', 'Visite 1'])
  })

  it('leaves the history alone: Back does not go through the stages seen', async () => {
    function Back() {
      const navigate = useNavigate()
      return <button onClick={() => void navigate(-1)}>Retour</button>
    }
    const { location } = show([makeFavorite('a1')], undefined, '/favoris', <Back />)
    await userEvent.click(await screen.findByRole('button', { name: 'Visite 0' }))
    await userEvent.click(screen.getByRole('button', { name: 'Retour' }))
    expect(location.current).toBe('/favoris?etape=visit')
  })

  it('moves a favourite to its new group and keeps the keyboard on its field', async () => {
    show([makeFavorite('a1'), makeFavorite('a2'), makeFavorite('v1', { stage: 'visit' })])
    const stage = within(await card('a1')).getByRole('combobox')
    await userEvent.selectOptions(stage, 'Visite')
    await waitFor(() => expect(headings()).toEqual(['À étudier 1', 'Visite 2']))
    expect(within(await card('a1')).getByRole('combobox')).toBe(stage)
    expect(stage).toHaveFocus()
  })

  it('draws an ad at once among the others when its heart is pressed', async () => {
    const heart = <FavoriteButton card={makeCard('n1', { price: 199_000 })} />
    const { api } = show([makeFavorite('a1')], undefined, '/favoris', heart)
    await card('a1')
    api.mockImplementation(() => new Promise(() => {}))
    await userEvent.click(screen.getByRole('button', { name: 'Ajouter aux favoris' }))
    // The server has not answered: the first stage, and nothing written yet.
    expect(headings()).toEqual(['À étudier 2'])
    const added = within(await card('n1'))
    expect(added.getByText(/^199\s000\s€$/)).toBeInTheDocument()
    expect(added.getByRole('button', { name: /^Ajouter un suivi/ })).toBeInTheDocument()
  })

  it('still gets the ads asked for when a stage is saved before they arrive', async () => {
    const held = holdReplies()
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('a1')] }),
      'GET /api/v1/listings/cards': held.reply([makeCard('a1')]),
      'PATCH /api/v1/me/favorites/a1': () => ({ body: makeFavorite('a1', { stage: 'visit' }) }),
    })
    renderPage(<FavoritesPage />)
    await userEvent.selectOptions(within(await card('a1')).getByRole('combobox'), 'Visite')
    await waitFor(() => expect(headings()).toEqual(['Visite 1']))
    held.release()
    expect(await screen.findByText('Appartement, 3 pièces, 63 m²')).toBeInTheDocument()
  })

  it('keeps an ad that left the site, marked, with its note', async () => {
    show(
      [
        makeFavorite('gone', { note: 'Dommage' }),
        makeFavorite('lost', { price: 198_000, title: 'T2 avec balcon' }),
        makeFavorite('here'),
      ],
      [
        makeCard('gone', { removed_at: 1_797_000_000, images: ['https://img.test/g.jpg'] }),
        makeCard('here', { images: ['https://img.test/h.jpg'] }),
      ],
    )
    expect(await screen.findByText(/^Annonce retirée le 11 déc\. 2026$/)).toBeInTheDocument()
    expect(within(await card('gone')).getByText('Dommage')).toBeInTheDocument()
    expect((await card('gone')).querySelector('img')).toHaveClass('grayscale')
    expect((await card('here')).querySelector('img')).not.toHaveClass('grayscale')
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
    expect(screen.queryByText(/retirée|marché/)).not.toBeInTheDocument()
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
    expect(bar.getByRole('status')).toHaveTextContent(
      '2 biens choisis · ventes seulement, 4 au plus',
    )
    await userEvent.click(await box('a3'))
    await userEvent.click(await box('a4'))
    expect(await box('a5')).toBeDisabled()
    expect(within(await card('a5')).getByText('(4 biens au plus)')).toBeInTheDocument()
    await userEvent.click(await box('a1'))
    expect(location.current).toBe('/favoris?choix=a2%2Ca3%2Ca4')
    expect(await box('a5')).toBeEnabled()
    await userEvent.click(bar.getByRole('button', { name: 'Tout décocher' }))
    expect(location.current).toBe('/favoris')
    expect(screen.queryByRole('region', { name: 'Comparaison' })).not.toBeInTheDocument()
  })

  it('compares rentals together, not with a sale', async () => {
    show(
      [
        makeFavorite('r1', { kind: 'for_rent' }),
        makeFavorite('r2', { kind: 'for_rent' }),
        makeFavorite('a1'),
      ],
      undefined,
      '/favoris?choix=r1,r2',
    )
    const bar = within(await screen.findByRole('region', { name: 'Comparaison' }))
    expect(bar.getByRole('status')).toHaveTextContent(
      '2 biens choisis · locations seulement, 4 au plus',
    )
    expect(within(await card('a1')).getByText('(pas avec des locations)')).toBeInTheDocument()
  })

  it('keeps both of two boxes ticked in a row, faster than the address follows', async () => {
    const { location } = show([makeFavorite('a1'), makeFavorite('a2')])
    const first = within(await card('a1')).getByRole('checkbox')
    const second = within(await card('a2')).getByRole('checkbox')
    // As a browser runs them: `act` would wait for the address between the two.
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', false)
    first.click()
    await Promise.resolve()
    second.click()
    await waitFor(() => expect(location.current).toBe('/favoris?choix=a1%2Ca2'))
  })

  it('takes from the address four ads at most, and none that is not a favourite', async () => {
    const favorites = ['a1', 'a2', 'a3', 'a4', 'a5'].map((id) => makeFavorite(id))
    const { unmount } = show(favorites, undefined, '/favoris?choix=a1,a2,a3,a4,a5')
    expect(await screen.findByRole('link', { name: 'Comparer' })).toHaveAttribute(
      'href',
      '/favoris/comparer?biens=a1,a2,a3,a4',
    )
    unmount()
    show(favorites, undefined, '/favoris?choix=inconnu')
    await card('a1')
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
    expect(await screen.findByText(/^Aucun favori\./)).toHaveTextContent(
      'Aucun favori. Touchez le cœur d’une annonce pour la retrouver ici.',
    )
    expect(screen.getByRole('link', { name: 'annonce' })).toHaveAttribute('href', '/annonces')
    unmount()
    const held = holdReplies()
    const api = stubApi({
      'GET /api/v1/me/favorites': async () => {
        await held.reply(null)()
        return { status: 500, body: {} }
      },
    })
    renderPage(<FavoritesPage />)
    // Blocks where the favourites will be, not a blank page.
    const loading = screen.getByRole('status', { name: 'Chargement des favoris…' })
    expect(loading.querySelector('.bg-panel-hover')).not.toBeNull()
    held.release()
    expect(await screen.findByRole('alert')).toHaveTextContent('Les favoris ne se chargent pas.')
    // Without the list, there is no ad to ask for.
    expect(sent(api)).toEqual(['GET /api/v1/me/favorites'])
  })
})
