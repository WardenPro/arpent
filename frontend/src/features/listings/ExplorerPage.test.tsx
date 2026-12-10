import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { makeCard, makePage, renderPage, stubApi } from '../../test/utils'
import { ExplorerPage } from './ExplorerPage'

vi.mock('./ResultsMap', () => ({
  default: ({ listings }: { listings: unknown[] }) => (
    <div data-testid="results-map">{listings.length} sur la carte</div>
  ),
}))

const queries = (spy: ReturnType<typeof stubApi>) =>
  spy.mock.calls
    .map(([req]) => new URL((req as Request).url))
    .filter((u) => u.pathname === '/api/v1/listings')

describe('ExplorerPage', () => {
  it('shows the cards of capture 3 and the count', async () => {
    stubApi({
      '/api/v1/listings': () => ({
        body: makePage(
          [
            makeCard('a', {
              market: { decote_pct: 27.6 },
              is_new: true,
              images: ['https://img.leboncoin.fr/1.jpg'],
            }),
            makeCard('b', { kind: 'for_rent', price: 1400, dpe: 'G', seller_kind: 'pro' }),
          ],
          { total: 1234, median_ppsqm: 4100 },
        ),
      }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    expect(screen.getByRole('heading', { name: 'Explorer les annonces' })).toBeInTheDocument()
    expect(screen.getByLabelText('Chargement des annonces')).toBeInTheDocument()
    const cards = await screen.findAllByRole('article')
    expect(cards).toHaveLength(2)
    const first = within(cards[0]!)
    expect(first.getByText('Opportunité, 28 % sous le marché')).toBeInTheDocument()
    expect(first.getByText('Nouvelle annonce')).toBeInTheDocument()
    expect(first.getByRole('link', { name: 'Appartement, 3 pièces, 63 m²' })).toHaveAttribute(
      'href',
      '/annonces/a',
    )
    expect(first.getByText('Particulier')).toBeInTheDocument()
    const second = within(cards[1]!)
    expect(second.getByText(/1.400 € \/mois/)).toBeInTheDocument()
    expect(second.queryByText(/€\/m²/)).not.toBeInTheDocument()
    expect(screen.getByText(/1.234 biens/)).toBeInTheDocument()
    expect(screen.getByText(/Médiane de la sélection/)).toBeInTheDocument()
  })

  it('searches from the box, shows chips, and removes them', async () => {
    const spy = stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      '/api/v1/listings/parse': () => ({
        body: {
          filters: { property_type: 'apartment', city: 'La Ciotat', q: 'vue mer' },
          chips: [],
        },
      }),
    })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces?sort=discount' })
    await screen.findAllByRole('article')
    await userEvent.type(screen.getByRole('searchbox'), 'appartements vus mer à la Ciotat{Enter}')
    await waitFor(() => expect(location.current).toContain('city=La+Ciotat'))
    expect(location.current).toContain('sort=discount')
    const chips = screen.getByRole('list', { name: 'Filtres actifs' })
    expect(
      within(chips)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Appartement', 'La Ciotat', 'Vue mer', 'Tout effacer'])
    await userEvent.click(screen.getByRole('button', { name: 'Retirer La Ciotat' }))
    await waitFor(() => expect(location.current).not.toContain('city='))
    await userEvent.click(screen.getByRole('button', { name: 'Tout effacer' }))
    await waitFor(() => expect(location.current).toBe('/annonces?sort=discount'))
    await waitFor(() => expect(queries(spy).at(-1)?.searchParams.get('sort')).toBe('discount'))
  })

  it('falls back to keywords when the parser is down', async () => {
    stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      '/api/v1/listings/parse': () => ({ status: 503, body: { detail: 'données indisponibles' } }),
    })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces' })
    await userEvent.type(screen.getByRole('searchbox'), 'piscine{Enter}')
    await waitFor(() => expect(location.current).toBe('/annonces?q=piscine'))
  })

  it('switches mode, sort and view through the URL', async () => {
    stubApi({ '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }) })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces' })
    await screen.findAllByRole('article')
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    await waitFor(() => expect(location.current).toBe('/annonces?kind=for_rent'))
    expect(screen.getByRole('button', { name: 'Location' })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.selectOptions(screen.getByLabelText('Trier par'), 'price_asc')
    await waitFor(() => expect(location.current).toContain('sort=price_asc'))
    await userEvent.click(screen.getByRole('button', { name: /Carte/ }))
    expect(await screen.findByTestId('results-map')).toHaveTextContent('1 sur la carte')
    expect(location.current).toContain('vue=carte')
    // A new search forgets what was searched, not how it is displayed.
    await userEvent.click(screen.getByRole('button', { name: /Nouvelle recherche/ }))
    await waitFor(() => expect(location.current).toBe('/annonces?vue=carte'))
  })

  it('applies the filters drawer and counts its filters', async () => {
    stubApi({ '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }) })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces?city=Nancy' })
    await userEvent.click(screen.getByRole('button', { name: /^Filtres/ }))
    const dialog = screen.getByRole('dialog', { name: 'Filtres' })
    await userEvent.selectOptions(within(dialog).getByLabelText('Type de bien'), 'house')
    await userEvent.type(within(dialog).getByLabelText('Prix (€) maximum'), '300000')
    await userEvent.selectOptions(within(dialog).getByLabelText('DPE au plus'), 'D')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Appliquer' }))
    await waitFor(() =>
      expect(location.current).toBe(
        '/annonces?city=Nancy&dpe_max=D&price_max=300000&property_type=house',
      ),
    )
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: /^Filtres/ })).toHaveTextContent('3')
    await userEvent.click(screen.getByRole('button', { name: /^Filtres/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Réinitialiser' }))
    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(location.current).toContain('dpe_max=D')
  })

  it('loads the next page on demand', async () => {
    stubApi({
      '/api/v1/listings': (url) => {
        const page = Number(url.searchParams.get('page'))
        return { body: makePage([makeCard(`p${page}`)], { total: 25, page, page_size: 20 }) }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    await userEvent.click(await screen.findByRole('button', { name: 'Afficher plus' }))
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2))
    expect(screen.queryByRole('button', { name: 'Afficher plus' })).not.toBeInTheDocument()
  })

  it('draws every loaded page on the map, and loads the next one from there', async () => {
    const spy = stubApi({
      '/api/v1/listings': (url) => {
        const page = Number(url.searchParams.get('page'))
        return { body: makePage([makeCard(`p${page}`)], { total: 25, page, page_size: 20 }) }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces?vue=carte' })
    expect(await screen.findByTestId('results-map')).toHaveTextContent('1 sur la carte')
    // Under the map, no scroll sentinel to fire it: only the reader asks.
    expect(queries(spy)).toHaveLength(1)
    await userEvent.click(screen.getByRole('button', { name: 'Afficher plus' }))
    await waitFor(() =>
      expect(screen.getByTestId('results-map')).toHaveTextContent('2 sur la carte'),
    )
    expect(screen.getByText('2 annonces chargées sur 25.')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Afficher plus' })).not.toBeInTheDocument()
  })

  it('has empty and error states', async () => {
    stubApi({ '/api/v1/listings': () => ({ body: makePage([]) }) })
    const empty = renderPage(<ExplorerPage />, { path: '/annonces?city=Nulle+Part' })
    expect(await screen.findByText('Aucune annonce ne correspond')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
    await waitFor(() => expect(empty.location.current).toBe('/annonces'))
    empty.unmount()

    let calls = 0
    stubApi({
      '/api/v1/listings': () =>
        ++calls === 1
          ? { status: 503, body: { detail: 'données indisponibles' } }
          : { body: makePage([makeCard('z')]) },
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    expect(await screen.findByText('Données indisponibles')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findByRole('article')).toBeInTheDocument()
  })
})

describe('ExplorerPage — saved searches and favourites', () => {
  it('saves the current search under a name', async () => {
    const spy = stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      'POST /api/v1/me/searches': async (_u, req) => {
        expect(await req.json()).toEqual({
          name: 'La Ciotat · Vue mer',
          query: 'city=La+Ciotat&q=vue+mer&vue=carte',
          watch: false,
          alert_new: false,
          alert_price_drop: false,
          watch_every_h: 24,
        })
        return {
          status: 201,
          body: { id: 's1', name: 'La Ciotat · Vue mer', query: 'x', created_at: 1 },
        }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces?city=La+Ciotat&q=vue+mer&vue=carte' })
    await userEvent.click(screen.getByRole('button', { name: /Sauvegarder/ }))
    const dialog = screen.getByRole('dialog', { name: 'Sauvegarder la recherche' })
    expect(within(dialog).getByLabelText('Nom')).toHaveValue('La Ciotat · Vue mer')
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(spy.mock.calls.some(([r]) => (r as Request).method === 'POST')).toBe(true)
  })

  it('ticks the veille IA with its kinds and rhythm when saving', async () => {
    let body: unknown = null
    stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      'POST /api/v1/me/searches': async (_u, req) => {
        body = await req.json()
        return { status: 201, body: { id: 's1', name: 'x', query: 'x', created_at: 1 } }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces?city=Nancy' })
    await userEvent.click(screen.getByRole('button', { name: /Sauvegarder/ }))
    const dialog = screen.getByRole('dialog', { name: 'Sauvegarder la recherche' })
    expect(within(dialog).queryByLabelText('Fréquence')).not.toBeInTheDocument()
    await userEvent.click(within(dialog).getByLabelText('Veille IA'))
    await userEvent.selectOptions(within(dialog).getByLabelText('Fréquence'), '6')
    await userEvent.click(within(dialog).getByLabelText('Nouveautés'))
    await userEvent.click(within(dialog).getByLabelText('Baisses de prix'))
    // Neither kind ticked: nothing to watch, nothing to save.
    expect(within(dialog).getByRole('button', { name: 'Enregistrer' })).toBeDisabled()
    await userEvent.click(within(dialog).getByLabelText('Baisses de prix'))
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(body).toEqual({
      name: 'Nancy',
      query: 'city=Nancy',
      watch: true,
      alert_new: false,
      alert_price_drop: true,
      watch_every_h: 6,
    })
  })

  it('shows a refused save and rolls back a refused favourite', async () => {
    stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      'POST /api/v1/me/searches': () => ({
        status: 409,
        body: { detail: 'au plus 100 recherches' },
      }),
      'PUT /api/v1/me/favorites/a': () => ({
        status: 409,
        body: { detail: 'au plus 500 favoris' },
      }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    await userEvent.click(screen.getByRole('button', { name: /Sauvegarder/ }))
    expect(screen.getByLabelText('Nom')).toHaveValue('Toutes les annonces')
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('au plus 100 recherches')
    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter aux favoris' }))
    expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toHaveAttribute(
      'aria-pressed',
      'false',
    )
  })
})
