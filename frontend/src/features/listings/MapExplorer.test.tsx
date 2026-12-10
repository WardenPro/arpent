import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { MapListing } from '../../api/client'
import { makeCard, makePage, renderPage, stubApi } from '../../test/utils'
import { ExplorerPage } from './ExplorerPage'
import { MapExplorer, type MapExplorerProps } from './MapExplorer'
import type { ResultsMapProps } from './ResultsMap'

/**
 * The map itself is MapLibre (ResultsMap.test.tsx): here a stand-in that
 * reports a box on mount, lists the pins it is given as buttons, and shows
 * the props the page passes it.
 */
const seen = vi.hoisted(() => ({ props: null as null | ResultsMapProps, frames: [] as unknown[] }))
vi.mock('./ResultsMap', async () => {
  const { useEffect } = await import('react')
  return {
    default: function FakeMap(props: ResultsMapProps) {
      seen.props = props
      const { onMove, frame } = props
      useEffect(() => onMove([5.5, 43, 5.7, 43.3], 12), [onMove])
      useEffect(() => {
        seen.frames.push(frame)
      }, [frame])
      return (
        <div
          data-testid="results-map"
          data-highlighted={props.highlighted ?? ''}
          data-selected={props.selected.join(',')}
          data-base={props.base}
          data-tool={props.tool}
          data-prices={String(props.layers.prices)}
          data-pins={String(props.layers.pins)}
        >
          {props.pins.map((p) => (
            <button key={p.id} type="button" onClick={() => props.onSelect([p.id])}>
              épingle {p.id}
            </button>
          ))}
          <button type="button" onClick={() => props.onSelect(['a', 'far'])}>
            groupe serré
          </button>
          <button type="button" onClick={() => props.onOpen('c')}>
            ouvrir c
          </button>
          <button type="button" onClick={() => props.onMapClick?.({ lng: 5.6, lat: 43.2 })}>
            clic sur la carte
          </button>
        </div>
      )
    },
  }
})

const pin = (id: string): MapListing => ({
  id,
  title: `Appartement ${id}`,
  price: 250_000,
  kind: 'for_sale',
  property_type: 'apartment',
  surface: 62.5,
  rooms: 3,
  city: 'La Ciotat',
  lat: 43.17,
  lng: 5.6,
})

const CARDS = [
  makeCard('a', {
    price: 450_000,
    price_per_sqm: 4945,
    property_type: 'house',
    rooms: 5,
    surface: 91,
    city: 'Bordeaux',
    zipcode: '33200',
    lat: 44.84,
    lng: -0.6,
  }),
  makeCard('b', { lat: 44.9, lng: -0.5 }),
  makeCard('c', { lat: null, lng: null }),
]

type Routes = Parameters<typeof stubApi>[0]

function world(extra: Routes = {}) {
  return stubApi({
    '/api/v1/listings': (url) => {
      const page = Number(url.searchParams.get('page'))
      return { body: makePage(page === 1 ? CARDS : [makeCard(`p${page}`)], { total: 184, page }) }
    },
    '/api/v1/map/listings': () => ({
      body: { listings: ['a', 'b', 'far'].map(pin), total: 3, truncated: false, too_wide: false },
    }),
    '/api/v1/map/communes': () => ({
      body: {
        type: 'FeatureCollection',
        features: [],
        communes: [],
        breaks: [3000, 3500, 4000, 4500, 5000],
        too_wide: false,
        truncated: false,
        value_kind: 'weighted_cell_medians',
        zone: { communes: 4, sales: 120, ads: 9, median_ppsqm: 4100 },
      },
    }),
    '/api/v1/listings/cards': (url) => ({
      body: url.searchParams.getAll('ids').map((id) => makeCard(id, { price: 698_000 })),
    }),
    ...extra,
  })
}

const requests = (spy: ReturnType<typeof stubApi>, path: string) =>
  spy.mock.calls.map(([req]) => new URL((req as Request).url)).filter((u) => u.pathname === path)

const openMap = async (query = 'city=Bordeaux&vue=carte', extra: Routes = {}) => {
  const spy = world(extra)
  const utils = renderPage(<ExplorerPage />, { path: `/annonces?${query}` })
  await screen.findByRole('list', { name: 'Annonces' })
  return { spy, ...utils }
}

const column = () => screen.getByRole('complementary', { name: 'Liste des annonces' })
const row = (id: string) =>
  within(screen.getByRole('list', { name: 'Annonces' }))
    .getAllByRole('link')
    .find((l) => l.getAttribute('href') === `/annonces/${id}`)!
    .closest('article')!

describe('Explorer — map view', () => {
  it('lists the search on the left: count, compact cards, numbered pages', async () => {
    const { spy, location } = await openMap()
    expect(screen.getByRole('heading', { name: 'Explorer les annonces' })).toHaveClass('sr-only')
    expect(within(column()).getByRole('heading', { name: /184\sbiens/ })).toBeInTheDocument()
    const first = row('a')
    expect(first).toHaveTextContent(/450\s000\s€/)
    expect(first).toHaveTextContent(/4\s945\s€\/m²/)
    expect(first).toHaveTextContent('Bordeaux (33200) — 5 p. · 91 m²')
    expect(within(first).getByRole('link')).toHaveAttribute('href', '/annonces/a')
    // The counter of the top right says the same total.
    expect(screen.getByText('184', { selector: 'span' })).toHaveTextContent(/184\sbiens/)

    const pages = screen.getByRole('navigation', { name: 'Pages de résultats' })
    expect(
      within(pages)
        .getAllByRole('button')
        .map((b) => b.getAttribute('aria-label')),
    ).toEqual(['Page précédente', 'Page 1', 'Page 2', 'Page 10', 'Page suivante'])
    expect(within(pages).getByRole('button', { name: 'Page 1' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(within(pages).getByRole('button', { name: 'Page précédente' })).toBeDisabled()
    await userEvent.click(within(pages).getByRole('button', { name: 'Page 2' }))
    await waitFor(() => expect(location.current).toBe('/annonces?city=Bordeaux&vue=carte&page=2'))
    expect(await screen.findByRole('link', { name: 'Appartement à vendre' })).toHaveAttribute(
      'href',
      '/annonces/p2',
    )
    expect(requests(spy, '/api/v1/listings').at(-1)?.searchParams.get('page')).toBe('2')
    await userEvent.click(screen.getByRole('button', { name: 'Page suivante' }))
    await waitFor(() => expect(location.current).toContain('page=3'))
  })

  it('opens on the page the URL names, and a new filter goes back to page 1', async () => {
    const { location } = await openMap('city=Bordeaux&page=3&vue=carte')
    expect(screen.getByRole('button', { name: 'Page 3' })).toHaveAttribute('aria-current', 'page')
    await userEvent.selectOptions(screen.getByLabelText('Trier par'), 'price_asc')
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Bordeaux&sort=price_asc&vue=carte'),
    )
  })

  it('pins the search inside the box shown, with its filters and not its page', async () => {
    const { spy } = await openMap('city=Bordeaux&price_max=500000&sort=price_asc&page=2&vue=carte')
    await screen.findByRole('button', { name: 'épingle far' })
    const asked = requests(spy, '/api/v1/map/listings').at(-1)!.searchParams
    expect(asked.get('city')).toBe('Bordeaux')
    expect(asked.get('price_max')).toBe('500000')
    expect(asked.get('kind')).toBe('for_sale')
    expect(asked.has('sort') || asked.has('page')).toBe(false)
    // The box reported by the map, with a margin: 15 % of its size on each side.
    expect(asked.get('bbox')).toBe('5.470,42.955,5.730,43.345')
    expect(requests(spy, '/api/v1/map/communes').at(-1)?.searchParams.get('kind')).toBe('for_sale')
  })

  it('lights up the pin of the row under the mouse or the keyboard focus', async () => {
    await openMap()
    const map = screen.getByTestId('results-map')
    await userEvent.hover(row('a'))
    expect(map).toHaveAttribute('data-highlighted', 'a')
    await userEvent.unhover(row('a'))
    expect(map).toHaveAttribute('data-highlighted', '')
    act(() => within(row('a')).getByRole('link').focus())
    expect(map).toHaveAttribute('data-highlighted', 'a')
  })

  it('puts the row of a clicked pin forward, and fetches one the page does not list', async () => {
    const { spy } = await openMap()
    await userEvent.click(await screen.findByRole('button', { name: 'épingle b' }))
    const b = row('b')
    expect(b).toHaveAttribute('data-active', 'true')
    expect(within(b).getByRole('link')).toHaveAttribute('aria-current', 'true')
    expect(screen.getByTestId('results-map')).toHaveAttribute('data-selected', 'b')
    expect(screen.queryByRole('region', { name: 'Sélection sur la carte' })).not.toBeInTheDocument()

    // Not on this page: fetched apart, shown above the rows.
    await userEvent.click(screen.getByRole('button', { name: 'épingle far' }))
    const featured = await screen.findByRole('region', { name: 'Sélection sur la carte' })
    expect(within(featured).getByRole('link')).toHaveAttribute('href', '/annonces/far')
    expect(featured).toHaveTextContent(/698\s000\s€/)
    expect(requests(spy, '/api/v1/listings/cards').at(-1)?.searchParams.getAll('ids')).toEqual([
      'far',
    ])
    expect(b).not.toHaveAttribute('data-active')
    await userEvent.click(within(featured).getByRole('button', { name: 'Retirer la sélection' }))
    expect(screen.queryByRole('region', { name: 'Sélection sur la carte' })).not.toBeInTheDocument()
    expect(screen.getByTestId('results-map')).toHaveAttribute('data-selected', '')
  })

  it('shows the ads of a tight group: those on the page lit, the others apart', async () => {
    await openMap()
    await userEvent.click(screen.getByRole('button', { name: 'groupe serré' }))
    expect(row('a')).toHaveAttribute('data-active', 'true')
    const featured = await screen.findByRole('region', { name: 'Sélection sur la carte' })
    expect(
      within(featured)
        .getAllByRole('link')
        .map((l) => l.getAttribute('href')),
    ).toEqual(['/annonces/far'])
  })

  it('opens the ad the map asks for', async () => {
    const { location } = await openMap()
    await userEvent.click(screen.getByRole('button', { name: 'ouvrir c' }))
    expect(location.current).toBe('/annonces/c')
  })

  it('frames a new search on its ads, not a new page', async () => {
    seen.frames = []
    const { location } = await openMap()
    await waitFor(() => expect(seen.frames.at(-1)).toEqual([-0.6, 44.84, -0.5, 44.9]))
    const framed = seen.frames.length
    await userEvent.click(screen.getByRole('button', { name: 'Page 2' }))
    await screen.findByRole('link', { name: 'Appartement à vendre' })
    expect(seen.frames).toHaveLength(framed)
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Bordeaux&kind=for_rent&vue=carte'),
    )
    await waitFor(() => expect(seen.frames.length).toBeGreaterThan(framed))
  })

  it('keeps the filters in the URL through Vente | Location and Liste | Carte', async () => {
    const { location, spy } = await openMap('city=Bordeaux&property_type=house&page=2&vue=carte')
    const mode = screen.getByRole('group', { name: 'Type de transaction' })
    expect(within(mode).getByRole('button', { name: 'Vente' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await userEvent.click(within(mode).getByRole('button', { name: 'Location' }))
    await waitFor(() =>
      expect(location.current).toBe(
        '/annonces?city=Bordeaux&kind=for_rent&property_type=house&vue=carte',
      ),
    )
    await waitFor(() =>
      expect(requests(spy, '/api/v1/map/listings').at(-1)?.searchParams.get('kind')).toBe(
        'for_rent',
      ),
    )
    const view = screen.getByRole('group', { name: 'Affichage' })
    expect(within(view).getByRole('button', { name: /Carte/ })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await userEvent.click(within(view).getByRole('button', { name: /Liste/ }))
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Bordeaux&kind=for_rent&property_type=house'),
    )
    expect(screen.queryByTestId('results-map')).not.toBeInTheDocument()
    expect(await screen.findAllByRole('article')).toHaveLength(3)
    await userEvent.click(screen.getByRole('button', { name: /Carte/ }))
    await waitFor(() => expect(location.current).toContain('property_type=house&vue=carte'))
  })

  it('folds the column away and back on a wide screen', async () => {
    await openMap()
    expect(column()).not.toHaveClass('md:hidden')
    expect(screen.queryByRole('button', { name: /Déplier la liste/ })).not.toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Replier la liste' }))
    expect(column()).toHaveClass('md:hidden')
    await userEvent.click(screen.getByRole('button', { name: 'Déplier la liste (184 biens)' }))
    expect(column()).not.toHaveClass('md:hidden')
  })

  it('is a drawer on a phone, pulled up by its header or by a pin', async () => {
    vi.stubGlobal('matchMedia', (q: string) => ({ matches: q.includes('max-width'), media: q }))
    await openMap()
    const handle = screen.getByRole('button', { name: 'Afficher la liste' })
    expect(handle).toHaveAttribute('aria-expanded', 'false')
    expect(column()).toHaveAttribute('data-open', 'false')
    expect(column().className).toContain('max-md:translate-y-[calc(100%-4.25rem)]')
    await userEvent.click(handle)
    expect(column()).toHaveAttribute('data-open', 'true')
    expect(column().className).not.toContain('max-md:translate-y')
    await userEvent.click(screen.getByRole('button', { name: 'Abaisser la liste' }))
    expect(column()).toHaveAttribute('data-open', 'false')
    // A pin picked on the map pulls the drawer up to show its row.
    await userEvent.click(await screen.findByRole('button', { name: 'épingle b' }))
    expect(column()).toHaveAttribute('data-open', 'true')
  })

  it('floats the search: the place line, the chips, « Tout effacer »', async () => {
    const { location } = await openMap('city=Bordeaux&property_type=house&q=plein+pied&vue=carte', {
      '/api/v1/listings/parse': () => ({
        body: { filters: { property_type: 'apartment', city: 'Nancy' }, chips: [] },
      }),
    })
    const placeLine = screen.getByRole('list', { name: 'Lieu de la recherche' })
    expect(placeLine).toHaveTextContent('Bordeaux')
    const chips = screen.getByRole('list', { name: 'Filtres actifs' })
    expect(
      within(chips)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Maison', 'Plein pied', 'Tout effacer'])
    await userEvent.click(within(chips).getByRole('button', { name: 'Retirer Maison' }))
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Bordeaux&q=plein+pied&vue=carte'),
    )
    await userEvent.click(within(placeLine).getByRole('button', { name: 'Retirer Bordeaux' }))
    await waitFor(() => expect(location.current).toBe('/annonces?q=plein+pied&vue=carte'))
    expect(screen.queryByRole('list', { name: 'Lieu de la recherche' })).not.toBeInTheDocument()

    const box = screen.getByRole('searchbox', { name: 'Rechercher des annonces' })
    expect(box).toHaveAttribute('placeholder', 'Maison plein pied près de Bordeaux')
    await userEvent.type(box, 'appartement à Nancy')
    await userEvent.click(screen.getByRole('button', { name: 'Lancer la recherche' }))
    await waitFor(() =>
      expect(location.current).toBe('/annonces?city=Nancy&property_type=apartment&vue=carte'),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Tout effacer' }))
    await waitFor(() => expect(location.current).toBe('/annonces?vue=carte'))
  })

  it('saves the search without its page, opens the filters, starts afresh', async () => {
    let saved: unknown = null
    const { location } = await openMap('city=Bordeaux&price_max=500000&page=2&vue=carte', {
      'POST /api/v1/me/searches': async (_u, req) => {
        saved = await req.json()
        return { status: 201, body: { id: 's1', name: 'x', query: 'x', created_at: 1 } }
      },
    })
    expect(screen.getByRole('button', { name: /^Filtres/ })).toHaveTextContent('Filtres (1)')
    await userEvent.click(screen.getByRole('button', { name: /Sauvegarder/ }))
    const dialog = screen.getByRole('dialog', { name: 'Sauvegarder la recherche' })
    await userEvent.click(within(dialog).getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() =>
      expect(saved).toMatchObject({ query: 'city=Bordeaux&price_max=500000&vue=carte' }),
    )
    await userEvent.click(screen.getByRole('button', { name: /^Filtres/ }))
    const drawer = screen.getByRole('dialog', { name: 'Filtres' })
    await userEvent.selectOptions(within(drawer).getByLabelText('Type de bien'), 'house')
    await userEvent.click(within(drawer).getByRole('button', { name: 'Appliquer' }))
    await waitFor(() =>
      expect(location.current).toBe(
        '/annonces?city=Bordeaux&price_max=500000&property_type=house&vue=carte',
      ),
    )
    await userEvent.click(screen.getByRole('button', { name: /Nouvelle recherche/ }))
    await waitFor(() => expect(location.current).toBe('/annonces?vue=carte'))
  })

  it('switches basemap, layers and tools; sunlight is said to be coming, not faked', async () => {
    await openMap()
    const map = screen.getByTestId('results-map')
    const bases = screen.getByRole('group', { name: 'Fond de carte' })
    expect(within(bases).getByRole('button', { name: 'Plan' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await userEvent.click(within(bases).getByRole('button', { name: 'Satellite' }))
    expect(map).toHaveAttribute('data-base', 'satellite')
    await userEvent.click(within(bases).getByRole('button', { name: '3D' }))
    expect(map).toHaveAttribute('data-base', '3d')
    const sun = within(bases).getByRole('button', { name: 'Ensoleillement' })
    expect(sun).toHaveAttribute('aria-disabled', 'true')
    expect(sun).toHaveAttribute('title', 'Bientôt disponible')
    await userEvent.click(sun)
    expect(map).toHaveAttribute('data-base', '3d')

    await userEvent.click(screen.getByRole('button', { name: 'Calques' }))
    await userEvent.click(screen.getByRole('checkbox', { name: 'Prix au m²' }))
    expect(map).toHaveAttribute('data-prices', 'false')
    await userEvent.click(screen.getByRole('checkbox', { name: 'Annonces' }))
    expect(map).toHaveAttribute('data-pins', 'false')

    const tools = screen.getByRole('group', { name: 'Outils de la carte' })
    expect(within(tools).getByRole('button', { name: 'Sélection' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    await userEvent.click(within(tools).getByRole('button', { name: 'Règle' }))
    expect(map).toHaveAttribute('data-tool', 'measure')
    await userEvent.click(within(tools).getByRole('button', { name: 'Règle' }))
    expect(map).toHaveAttribute('data-tool', 'select')
    // No comparison panel plugged in: no count either.
    expect(within(tools).queryByText(/zones comparées/)).not.toBeInTheDocument()
  })

  it('draws the legend from the choropleth source: the ramp, its cut points, the zone', async () => {
    await openMap()
    const legend = await screen.findByRole('region', { name: 'Légende des prix' })
    await waitFor(() => expect(legend).toHaveTextContent(/4\s100\s€\/m²/))
    expect(legend).toHaveTextContent(/prix de vente \(€\/m², ventes\) · zone affichée/i)
    expect(legend).toHaveTextContent('120 ventes · 4 communes')
    for (const cut of ['3 000', '3 500', '4 000', '4 500', '5 000'])
      expect(legend.textContent?.replace(/\s/g, ' ')).toContain(cut)
    expect(within(legend).getAllByRole('listitem', { hidden: true })[0]).toHaveTextContent(
      /moins de 3\s000 €\/m²/,
    )
  })

  it('says when the pins stop short of the search, or need a closer zoom', async () => {
    await openMap('vue=carte', {
      '/api/v1/map/listings': () => ({
        body: { listings: [pin('a')], total: 4210, truncated: true, too_wide: false },
      }),
    })
    expect(
      await screen.findByText(/Les 1 annonces les plus récentes sur 4\s210 sont épinglées/),
    ).toBeInTheDocument()
  })

  it('has its empty and error states in the column', async () => {
    world({ '/api/v1/listings': () => ({ body: makePage([]) }) })
    const empty = renderPage(<ExplorerPage />, { path: '/annonces?city=Nulle&vue=carte' })
    expect(await screen.findByText('Aucune annonce ne correspond')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer les filtres' }))
    await waitFor(() => expect(empty.location.current).toBe('/annonces?vue=carte'))
    empty.unmount()

    let calls = 0
    world({
      '/api/v1/listings': () =>
        ++calls === 1
          ? { status: 503, body: { detail: 'données indisponibles' } }
          : { body: makePage([makeCard('z')]) },
    })
    renderPage(<ExplorerPage />, { path: '/annonces?vue=carte' })
    expect(await screen.findByText('Données indisponibles')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Réessayer' }))
    expect(await screen.findByRole('link', { name: 'Appartement à vendre' })).toBeInTheDocument()
  })
})

describe('MapExplorer — the panels’ places', () => {
  const base: MapExplorerProps = {
    filters: { city: 'Bordeaux' },
    page: 1,
    onFilters: vi.fn(),
    onPage: vi.fn(),
    onView: vi.fn(),
    onSearch: vi.fn(async () => {}),
    onReset: vi.fn(),
    onSave: vi.fn(),
    onOpenFilters: vi.fn(),
  }

  it('renders the comparables and building panels with the map’s state', async () => {
    world()
    const onCompare = vi.fn()
    const onMapClick = vi.fn()
    renderPage(
      <MapExplorer
        {...base}
        slots={{
          comparables: (map) => (
            <section aria-label="Zones comparables">
              zoom {map.zoom} · {map.kind} · {map.bbox?.join(',')}
            </section>
          ),
          building: (map) =>
            map.click && (
              <section aria-label="Fiche bâtiment">
                {map.click.lng},{map.click.lat} · {map.selected.join(',')}
              </section>
            ),
          comparedCount: 3,
          onCompare,
          onMapClick,
        }}
      />,
    )
    await screen.findByRole('list', { name: 'Annonces' })
    expect(screen.getByRole('region', { name: 'Zones comparables' })).toHaveTextContent(
      'zoom 12 · for_sale · 5.5,43,5.7,43.3',
    )
    expect(screen.queryByRole('region', { name: 'Fiche bâtiment' })).not.toBeInTheDocument()
    await userEvent.click(await screen.findByRole('button', { name: 'épingle b' }))
    await userEvent.click(screen.getByRole('button', { name: 'clic sur la carte' }))
    expect(onMapClick).toHaveBeenCalledWith({ lng: 5.6, lat: 43.2 })
    expect(screen.getByRole('region', { name: 'Fiche bâtiment' })).toHaveTextContent('5.6,43.2 · b')
    const compared = screen.getByRole('button', { name: /3 zones comparées/ })
    await userEvent.click(compared)
    expect(onCompare).toHaveBeenCalledOnce()
  })

  it('leaves no room for a panel that is not plugged in', async () => {
    world()
    renderPage(<MapExplorer {...base} />)
    await screen.findByRole('list', { name: 'Annonces' })
    expect(screen.queryByRole('region', { name: 'Zones comparables' })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'clic sur la carte' }))
    expect(screen.queryByRole('region', { name: 'Fiche bâtiment' })).not.toBeInTheDocument()
  })
})
