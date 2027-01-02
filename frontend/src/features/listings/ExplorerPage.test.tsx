import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { COVERAGE } from '../../test/mapFixtures'
import { makeCard, makePage, renderPage, sent, stubApi } from '../../test/utils'
import { Explorer, ExplorerPage } from './ExplorerPage'

// The map view has its own tests (MapExplorer.test.tsx): here only that it opens.
vi.mock('./ResultsMap', () => ({
  default: () => <div data-testid="results-map" />,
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

  it('says above a town’s ads how well it is followed, and only there', async () => {
    const spy = stubApi({
      '/api/v1/listings': () => ({ body: makePage([]) }),
      '/api/v1/listings/coverage': (url) => ({
        body: { ...COVERAGE, kind: url.searchParams.get('kind') },
      }),
    })
    const asked = () => sent(spy).filter((r) => r.includes('coverage'))
    const { unmount } = renderPage(<ExplorerPage />, { path: '/annonces?city=Nancy' })
    // An empty list too: is there nothing to sell, or was nothing read?
    expect(await screen.findByText('Aucune annonce ne correspond')).toBeVisible()
    expect(await screen.findByRole('region', { name: 'Suivi des annonces : Nancy' })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    await waitFor(() =>
      expect(asked()).toEqual([
        'GET /api/v1/listings/coverage?city=Nancy&kind=for_sale',
        'GET /api/v1/listings/coverage?city=Nancy&kind=for_rent',
      ]),
    )
    unmount()
    for (const path of ['/annonces', '/annonces?department=54', '/annonces?city=Nancy&kind=car']) {
      const page = renderPage(<ExplorerPage />, { path })
      expect(await screen.findByText('Aucune annonce ne correspond')).toBeVisible()
      page.unmount()
    }
    expect(asked()).toHaveLength(2)
  })

  it('filters the rentals on furnished: request, chip, saved search, then a sale drops it', async () => {
    let saved: { name?: string; query?: string } = {}
    const spy = stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      'POST /api/v1/me/searches': async (_url, request) => {
        saved = (await request.json()) as typeof saved
        return { status: 500, body: {} }
      },
    })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces?kind=for_rent' })
    await screen.findAllByRole('article')
    await userEvent.click(screen.getByRole('button', { name: 'Filtres' }))
    await userEvent.click(screen.getByRole('radio', { name: 'Non meublé' }))
    await userEvent.click(screen.getByRole('button', { name: 'Appliquer' }))
    expect(location.current).toBe('/annonces?furnished=false&kind=for_rent')
    await waitFor(() => expect(queries(spy).at(-1)?.searchParams.get('furnished')).toBe('false'))
    await userEvent.click(screen.getByRole('button', { name: 'Sauvegarder' }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() =>
      expect(saved).toMatchObject({ name: 'Non meublé', query: 'furnished=false&kind=for_rent' }),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(screen.getByRole('button', { name: 'Retirer Non meublé' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Vente' }))
    expect(location.current).toBe('/annonces')
    expect(screen.queryByRole('button', { name: 'Retirer Non meublé' })).not.toBeInTheDocument()
    await waitFor(() => expect(queries(spy).at(-1)?.searchParams.has('furnished')).toBe(false))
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
    expect(await screen.findByTestId('results-map')).toBeInTheDocument()
    expect(location.current).toContain('vue=carte')
    expect(location.current).toContain('sort=price_asc')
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

  it('stops when a full page contains the last result', async () => {
    const cards = Array.from({ length: 20 }, (_, i) => makeCard(String(i)))
    stubApi({
      '/api/v1/listings': () => ({ body: makePage(cards, { total: 20, page_size: 20 }) }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    expect(await screen.findAllByRole('article')).toHaveLength(20)
    expect(screen.queryByRole('button', { name: 'Afficher plus' })).not.toBeInTheDocument()
  })

  it.each([
    { first: 1, total: 21, next: 2 },
    { first: 1, total: 25, next: 2 },
    { first: 500, total: 10001, next: 501 },
    { first: 761, total: 15225, next: 762 },
  ])('loads page $next on demand and stops with $total results', async ({ first, total, next }) => {
    const spy = stubApi({
      '/api/v1/listings': (url) => {
        // Start near the last page without having to fetch hundreds of pages.
        const p = url.searchParams
        const page = Math.max(first, Number(p.get('page') ?? Number(p.get('offset')) / 20 + 1))
        return { body: makePage([makeCard(`p${page}`)], { total, page, page_size: 20 }) }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    await userEvent.click(await screen.findByRole('button', { name: 'Afficher plus' }))
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2))
    const request = queries(spy).at(-1)!.searchParams
    if (next <= 500) expect(request.get('page')).toBe(String(next))
    else expect(request.get('offset')).toBe(String((next - 1) * 20))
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
          alert_email: false,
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

  it('saves a sale without the rentals’ filter left in its address', async () => {
    let query: string | undefined
    stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a')]) }),
      'POST /api/v1/me/searches': async (_u, req) => {
        query = ((await req.json()) as { query: string }).query
        return { status: 500, body: {} }
      },
    })
    renderPage(<ExplorerPage />, { path: '/annonces?city=Nancy&furnished=true' })
    await userEvent.click(screen.getByRole('button', { name: /Sauvegarder/ }))
    await userEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(query).toBe('city=Nancy'))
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
      alert_email: false,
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

// Régression : l'URL est l'état, l'API reçoit exactement les filtres, la vue
// (liste | carte) survit à chaque changement de filtre.
describe('ExplorerPage — URL, API et vue', () => {
  const page = () => ({ body: makePage([makeCard('a'), makeCard('b')]) })

  it('sends the URL filters to the API, page 1 of 20, without the view', async () => {
    const spy = stubApi({ '/api/v1/listings': page })
    renderPage(<ExplorerPage />, {
      path: '/annonces?city=Nancy&price_max=300000&kind=for_rent&sort=discount&q=balcon&vue=carte&junk=1',
    })
    await screen.findByTestId('results-map')
    const params = Object.fromEntries(queries(spy).at(-1)!.searchParams)
    expect(params).toEqual({
      city: 'Nancy',
      price_max: '300000',
      kind: 'for_rent',
      sort: 'discount',
      q: 'balcon',
      page: '1',
      page_size: '20',
    })
  })

  it('opens straight on the map, and « Liste » keeps the filters', async () => {
    stubApi({ '/api/v1/listings': page })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces?city=Nancy&vue=carte' })
    expect(await screen.findByTestId('results-map')).toBeInTheDocument()
    // The map view lists the same search in its column.
    const column = await screen.findByRole('list', { name: 'Annonces' })
    expect(within(column).getAllByRole('article')).toHaveLength(2)
    expect(screen.getByRole('button', { name: /Carte/ })).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(screen.getByRole('button', { name: /Liste/ }))
    await waitFor(() => expect(location.current).toBe('/annonces?city=Nancy'))
    expect(await screen.findAllByRole('article')).toHaveLength(2)
  })

  it('removing a chip or changing the sort on the map stays on the map', async () => {
    stubApi({ '/api/v1/listings': page })
    const { location } = renderPage(<ExplorerPage />, {
      path: '/annonces?city=Nancy&q=vue+mer&vue=carte',
    })
    await screen.findByTestId('results-map')
    await userEvent.click(screen.getByRole('button', { name: 'Retirer Vue mer' }))
    await waitFor(() => expect(location.current).toBe('/annonces?city=Nancy&vue=carte'))
    await userEvent.selectOptions(screen.getByLabelText('Trier par'), 'price_desc')
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Nancy&sort=price_desc&vue=carte'),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Tout effacer' }))
    await waitFor(() => expect(location.current).toBe('/annonces?sort=price_desc&vue=carte'))
    expect(screen.getByTestId('results-map')).toBeInTheDocument()
  })

  it('a search from the box on the map stays on the map and replaces the old search', async () => {
    stubApi({
      '/api/v1/listings': page,
      '/api/v1/listings/parse': () => ({
        body: { filters: { city: 'Rennes', property_type: 'house' }, chips: [] },
      }),
    })
    const { location } = renderPage(<ExplorerPage />, {
      path: '/annonces?city=Nancy&price_max=1&vue=carte',
    })
    await screen.findByTestId('results-map')
    await userEvent.type(screen.getByRole('searchbox'), 'maison à Rennes{Enter}')
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Rennes&property_type=house&vue=carte'),
    )
  })

  it('the parser can switch to rentals, and keeps the sort', async () => {
    stubApi({
      '/api/v1/listings': page,
      '/api/v1/listings/parse': () => ({
        body: {
          filters: { kind: 'for_rent', property_type: 'apartment', rooms_min: 2 },
          chips: [],
        },
      }),
    })
    const { location } = renderPage(<ExplorerPage />, { path: '/annonces?sort=price_asc' })
    await screen.findAllByRole('article')
    await userEvent.type(screen.getByRole('searchbox'), 'T2 à louer{Enter}')
    await waitFor(() =>
      expect(location.current).toBe(
        '/annonces?kind=for_rent&property_type=apartment&rooms_min=2&sort=price_asc',
      ),
    )
    expect(screen.getByRole('button', { name: 'Location' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('without the parser, the words are searched as is, mode and sort kept', async () => {
    stubApi({
      '/api/v1/listings': page,
      '/api/v1/listings/parse': () => ({ status: 500, body: { detail: 'boom' } }),
    })
    const { location } = renderPage(<ExplorerPage />, {
      path: '/annonces?kind=for_rent&sort=discount&city=Nancy',
    })
    await userEvent.type(screen.getByRole('searchbox'), 'piscine{Enter}')
    await waitFor(() =>
      expect(location.current).toBe('/annonces?kind=for_rent&q=piscine&sort=discount'),
    )
  })

  it('the Filtres button counts the drawer filters of the URL', async () => {
    stubApi({ '/api/v1/listings': page })
    renderPage(<ExplorerPage />, {
      path: '/annonces?property_type=house&price_min=0&seen_days=7&city=Nancy&q=x',
    })
    expect(screen.getByRole('button', { name: /^Filtres/ })).toHaveTextContent('Filtres3')
  })

  it('the drawer opens on the URL filters', async () => {
    stubApi({ '/api/v1/listings': page })
    renderPage(<ExplorerPage />, { path: '/annonces?price_max=250000&dpe_max=B' })
    await userEvent.click(screen.getByRole('button', { name: /^Filtres/ }))
    const dialog = screen.getByRole('dialog', { name: 'Filtres' })
    expect(within(dialog).getByLabelText('Prix (€) maximum')).toHaveValue(250000)
    expect(within(dialog).getByLabelText('DPE au plus')).toHaveValue('B')
  })

  it('flags a non-comparable price on the card even when the whole selection is ranked', async () => {
    const cards = [makeCard('special', { price_warning: 'Viager' }), makeCard('ordinary')]
    stubApi({
      '/api/v1/listings': () => ({ body: makePage(cards, { total: 2, ranked_within: 2 }) }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces?sort=discount' })
    const rows = await screen.findAllByRole('article')
    expect(rows[0]).toHaveTextContent('Viager · prix non comparable')
    expect(rows[1]).not.toHaveTextContent('prix non comparable')
    expect(screen.queryByText(/Tri calculé/)).toBeNull()
  })

  it('says when a ranked sort only looked at the most recent ads', async () => {
    stubApi({
      '/api/v1/listings': () => ({
        body: makePage([makeCard('a')], { total: 1500, ranked_within: 1000 }),
      }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces?sort=discount' })
    expect(
      await screen.findByText(
        'Tri calculé sur les 1000 annonces les plus récentes de la sélection.',
      ),
    ).toBeInTheDocument()
  })

  it('no ranking note and no median when the API gives none', async () => {
    stubApi({
      '/api/v1/listings': () => ({
        body: makePage([makeCard('a')], { total: 1, ranked_within: null, median_ppsqm: null }),
      }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces?sort=discount' })
    await screen.findByRole('article')
    expect(screen.queryByText(/Tri calculé/)).not.toBeInTheDocument()
    expect(screen.queryByText(/Médiane de la sélection/)).not.toBeInTheDocument()
    expect(screen.getByText('1 bien')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Afficher plus' })).not.toBeInTheDocument()
  })

  it.each([
    ['no unread sale', 4100, 0, null],
    [
      'one sale left out of the median',
      4100,
      1,
      '1 vente pas encore analysée : elle n’est pas dans la médiane.',
    ],
    [
      'several sales left out of the median',
      4100,
      3,
      '3 ventes pas encore analysées : elles ne sont pas dans la médiane.',
    ],
    ['the only sale unread', null, 1, 'Pas encore de médiane : 1 vente n’est pas encore analysée.'],
    [
      'every sale unread',
      null,
      12,
      'Pas encore de médiane : 12 ventes ne sont pas encore analysées.',
    ],
  ])('says which sales its median leaves out: %s', async (_case, median, unread, note) => {
    stubApi({
      '/api/v1/listings': () => ({
        body: makePage([makeCard('a')], { median_ppsqm: median, unread_sales: unread }),
      }),
    })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    await screen.findByRole('article')
    expect(screen.queryByText(/Médiane de la sélection/) !== null).toBe(median !== null)
    if (note) expect(screen.getByText(note)).toBeVisible()
    else expect(screen.queryByText(/pas encore/)).not.toBeInTheDocument()
  })

  it('a generic failure is « La recherche a échoué »', async () => {
    stubApi({ '/api/v1/listings': () => ({ status: 500, body: { detail: 'boom' } }) })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    expect(await screen.findByText('La recherche a échoué')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Réessayer' })).toBeInTheDocument()
  })

  it.each(['', '&vue=carte'])(
    'a car search is refused in words, with a way to the sales (%s)',
    async (view) => {
      const detail = 'la recherche de voitures est désactivée : Arpent ne couvre que l’immobilier'
      stubApi({
        '/api/v1/listings': (url) =>
          url.searchParams.get('kind') === 'car'
            ? { status: 409, body: { detail } }
            : { body: makePage([makeCard('a')]) },
      })
      const { location } = renderPage(<ExplorerPage />, {
        path: `/annonces?kind=car&brand=Peugeot${view}`,
      })
      expect(
        await screen.findByText(
          'La recherche de voitures est désactivée : Arpent ne couvre que l’immobilier',
        ),
      ).toBeInTheDocument()
      if (view) {
        // On a phone the reason sits in the drawer: it opens by itself, and still closes.
        const column = screen.getByRole('complementary', { name: 'Liste des annonces' })
        expect(column).toHaveAttribute('data-open', 'true')
        await userEvent.click(screen.getByRole('button', { name: 'Abaisser la liste' }))
        expect(column).toHaveAttribute('data-open', 'false')
      }
      // Asking again would be refused again.
      expect(screen.queryByRole('button', { name: 'Réessayer' })).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Voir les biens en vente' }))
      await waitFor(() => expect(location.current).toBe(`/annonces${view && '?vue=carte'}`))
      expect(await screen.findByRole('list', { name: 'Annonces' })).toBeInTheDocument()
    },
  )

  it('an empty selection on the map says so in the column, the price map stays', async () => {
    stubApi({ '/api/v1/listings': () => ({ body: makePage([]) }) })
    const { location } = renderPage(<ExplorerPage />, {
      path: '/annonces?city=Nulle+Part&sort=price_asc&vue=carte',
    })
    expect(await screen.findByText('Aucune annonce ne correspond')).toBeInTheDocument()
    expect(screen.getByTestId('results-map')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
    await waitFor(() => expect(location.current).toBe('/annonces?sort=price_asc&vue=carte'))
  })

  it('cards link to their detail page', async () => {
    stubApi({ '/api/v1/listings': page })
    renderPage(<ExplorerPage />, { path: '/annonces' })
    const links = (await screen.findAllByRole('article')).map((a) =>
      within(a).getByRole('link').getAttribute('href'),
    )
    expect(links).toEqual(['/annonces/a', '/annonces/b'])
  })
})

describe('Explorer in the split view', () => {
  /** The chat's right panel: its own state, the assistant's picks first. */
  function Split({ onPicked }: { onPicked: (picked: boolean) => void }) {
    const [params, setParams] = useState(() => new URLSearchParams('city=Nancy'))
    const [picked, setPicked] = useState(true)
    return (
      <Explorer
        params={params}
        onParams={setParams}
        selection={{
          ids: ['a', 'b'],
          picked,
          onPicked: (next) => {
            onPicked(next)
            setPicked(next)
          },
        }}
      />
    )
  }

  it('the map pins the whole search, in a frame; « Revenir à sa sélection » goes back', async () => {
    stubApi({
      '/api/v1/listings': () => ({ body: makePage([makeCard('a'), makeCard('z')]) }),
      '/api/v1/listings/cards': (url) => ({
        body: url.searchParams.getAll('ids').map((id) => makeCard(id)),
      }),
    })
    const onPicked = vi.fn()
    const { location } = renderPage(<Split onPicked={onPicked} />, { path: '/chat/1' })
    expect(await screen.findByText('2 annonces choisies par l’assistant')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Carte' }))
    // The map is the search's, not the picks': off them, and the page stays on the chat.
    expect(onPicked).toHaveBeenLastCalledWith(false)
    expect(await screen.findByTestId('results-map')).toBeInTheDocument()
    expect(screen.getByText('Toutes les annonces de sa recherche')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Explorer les annonces' }).tagName).toBe('H2')
    expect(location.current).toBe('/chat/1')

    await userEvent.click(screen.getByRole('button', { name: 'Revenir à sa sélection' }))
    expect(onPicked).toHaveBeenLastCalledWith(true)
    expect(screen.queryByTestId('results-map')).not.toBeInTheDocument()
    expect(await screen.findByText('2 annonces choisies par l’assistant')).toBeInTheDocument()
  })
})
