import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CommunesMap, MapListings } from '../../api/client'
import { SPLIT } from '../../test/mapFixtures'
import { holdReplies, renderPage, sent, stubApi } from '../../test/utils'
import { MapPage } from './MapPage'

// MapLibre needs WebGL; the page is tested against a stand-in that exposes
// the props it receives and lets the test fire the map's callbacks.
// `pending`: the map's code still on the way, as Suspense sees a lazy chunk.
const seen = vi.hoisted(() => ({
  props: {} as Record<string, unknown>,
  pending: undefined as Promise<never> | undefined,
}))
vi.mock('./CommuneMap', async () => {
  const { use } = await import('react')
  return {
    default: function CommuneMapStub(props: {
      onMove: (b: number[], z: number, live?: boolean) => void
      onSelect: (code: string) => void
      onOpen: (id: string) => void
      onUnavailable: () => void
    }) {
      if (seen.pending) use(seen.pending)
      seen.props = props
      return (
        <div>
          <button onClick={() => props.onMove([6.1, 48.6, 6.3, 48.8], 11)}>bouger</button>
          <button onClick={() => props.onMove([6.18, 48.69, 6.19, 48.7], 15)}>zoomer</button>
          <button onClick={() => props.onMove([6.2, 48.6, 6.4, 48.8], 11, true)}>glisser</button>
          <button onClick={() => props.onMove([6.3, 48.6, 6.5, 48.8], 11, true)}>
            glisser encore
          </button>
          <button onClick={() => props.onSelect('54395')}>choisir Nancy</button>
          <button onClick={() => props.onSelect('54547')}>choisir Vandœuvre</button>
          <button onClick={() => props.onOpen('ad/1')}>ouvrir</button>
          <button onClick={() => props.onUnavailable()}>sans WebGL</button>
        </div>
      )
    },
  }
})

const PINS: MapListings = {
  listings: [
    { id: 'ad/1', title: 'T3', price: 185000, kind: 'for_sale', lat: 48.695, lng: 6.185 },
    { id: 'ad2', title: 'T2', price: 120000, kind: 'for_sale', lat: 48.696, lng: 6.186 },
  ],
  total: 2,
  truncated: false,
  too_wide: false,
}

const NANCY = {
  code_commune: '54395',
  commune: 'Nancy',
  sales: 120,
  median_ppsqm: 2400,
  lat: 48.69,
  lng: 6.18,
  ads: 12,
}
const MAP: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [NANCY, { ...NANCY, code_commune: '54547', commune: 'Vandœuvre', ads: 0 }],
  departments: [],
  breaks: [2000, 2200, 2400, 2600, 2800],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
  caveats: [],
  zone: { communes: 2, departments: 0, sales: 240, ads: 1, median_ppsqm: 2350 },
}

describe('MapPage', () => {
  it('loads the visible box, shows the legend and opens a commune', async () => {
    const spy = stubApi({ 'GET /api/v1/map/communes': () => ({ body: MAP }) })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    const legend = await screen.findByRole('region', { name: 'Légende' })
    expect(legend).toHaveTextContent(/prix de vente \(€\/m², ventes\) · zone affichée/i)
    expect(await within(legend).findByText(/2\s350 €\/m²/)).toBeInTheDocument()
    expect(legend).toHaveTextContent('240 ventes · 2 communes · 1 annonce')
    expect(within(legend).getAllByRole('listitem')).toHaveLength(6)
    expect(within(legend).getByText('< 2 000 €/m²')).toBeInTheDocument()
    expect(sent(spy)).toContain(
      'GET /api/v1/map/communes?bbox=6.100%2C48.600%2C6.300%2C48.800&kind=for_sale',
    )
    // On a narrow panel the open commune covers the legend: CSS folds it then.
    const box = legend.parentElement as HTMLElement
    expect(box).toHaveClass('absolute', 'bottom-8')
    expect(box).not.toHaveClass('hidden')
    await userEvent.click(screen.getByRole('button', { name: 'choisir Vandœuvre' }))
    expect(seen.props.selected).toBe('54547')
    expect(screen.getByRole('complementary', { name: 'Commune : Vandœuvre' })).toBeVisible()
    await userEvent.click(screen.getByRole('button', { name: 'choisir Nancy' }))
    expect(seen.props.selected).toBe('54395')
    expect(box).toHaveClass('hidden', '@3xl/workspace:block')
    const panel = screen.getByRole('complementary', { name: 'Commune : Nancy' })
    expect(panel).toHaveTextContent('Prix de vente')
    expect(panel).toHaveTextContent('Ventes (DVF)120')
    expect(panel).toHaveTextContent('Ventes en ligne12')
    expect(
      within(panel).getByRole('link', { name: 'Voir les annonces de la commune' }),
    ).toHaveAttribute('href', '/annonces?kind=for_sale&city=Nancy')
    await userEvent.click(within(panel).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
    expect(box).not.toHaveClass('hidden')
  })

  it('drops the legend when the map cannot start: no box will ever load', async () => {
    stubApi({ 'GET /api/v1/map/communes': () => ({ body: MAP }) })
    renderPage(<MapPage />)
    expect(await screen.findByRole('region', { name: 'Légende' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'sans WebGL' }))
    expect(screen.queryByRole('region', { name: 'Légende' })).not.toBeInTheDocument()
  })

  it('changes the selected commune and the legend to monthly asking rents, even if none', async () => {
    let count = 7
    stubApi({
      'GET /api/v1/map/communes': (url) => ({
        body:
          url.searchParams.get('kind') === 'for_sale'
            ? MAP
            : {
                ...MAP,
                value_kind: 'median_asking_rent',
                breaks: count ? [12.5] : [],
                communes: count
                  ? [{ ...NANCY, sales: 0, rents: count, ads: count, median_ppsqm: 12.35 }]
                  : [],
                zone: {
                  communes: count ? 1 : 0,
                  sales: 0,
                  rents: count,
                  ads: count,
                  median_ppsqm: count ? 12.35 : null,
                },
              },
      }),
    })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    await screen.findByText(/2\s350 €\/m²/)
    await userEvent.click(screen.getByRole('button', { name: 'choisir Nancy' }))
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    const legend = screen.getByRole('region', { name: 'Légende' })
    expect(await within(legend).findByText('12,35 €/m²/mois')).toBeInTheDocument()
    expect(legend).toHaveTextContent('Loyers demandés (€/m²/mois)')
    expect(legend).toHaveTextContent('7 loyers')
    expect(legend).toHaveTextContent('12,5 €/m²/mois')
    const panel = screen.getByRole('complementary', { name: 'Commune : Nancy' })
    expect(panel).toHaveTextContent('12,35 €/m²/mois')
    expect(panel).toHaveTextContent('Loyers retenus7')
    expect(panel).toHaveTextContent('Locations en ligne7')
    expect(panel).not.toHaveTextContent(/vente|DVF/i)
    expect(within(panel).getByRole('link')).toHaveAttribute(
      'href',
      '/annonces?kind=for_rent&city=Nancy',
    )
    count = 0
    await userEvent.click(screen.getByRole('button', { name: 'zoomer' }))
    expect(await within(legend).findByText('Aucun loyer exploitable dans la zone.')).toBeVisible()
    expect(screen.getByRole('complementary')).toHaveTextContent('Loyer médian—')
  })

  describe('furnished or not', () => {
    const rents = (url: URL) => {
      const asked = url.searchParams.get('furnished')
      const split = asked === null ? SPLIT : null
      const caveats = [asked === null ? 'loyers de la zone mêlés' : 'un seul côté compté']
      const figures = { sales: 0, rents: 20, median_ppsqm: 15, by_furnishing: split }
      return {
        body: {
          ...MAP,
          furnished: asked === null ? null : asked === 'true',
          caveats: url.searchParams.get('kind') === 'for_rent' ? caveats : [],
          communes: [{ ...NANCY, ...figures }],
          zone: { ...MAP.zone, ...figures },
        },
      }
    }
    const choice = () => screen.getByRole('group', { name: 'Meublé ou non' })

    it('hands the estimates to the panel, and keeps none that is out of date', async () => {
      const reference = { source: 'Carte des loyers', year: 2025, surface: 52, furnished: false }
      stubApi({
        '/api/v1/map/communes': (url) => {
          const side = url.searchParams.get('furnished')
          return {
            body: {
              ...MAP,
              reference: url.searchParams.get('kind') === 'for_rent' ? reference : null,
              communes: side ? [] : [{ ...NANCY, median_ppsqm: null, reference_ppsqm: 12.4 }],
            },
          }
        },
      })
      renderPage(<MapPage />)
      await userEvent.click(await screen.findByText('bouger'))
      await userEvent.click(screen.getByRole('button', { name: 'Location' }))
      await screen.findByText(/^Loyers estimés/)
      await userEvent.click(screen.getByText('choisir Nancy'))
      const panel = () => screen.getByRole('complementary', { name: 'Commune : Nancy' })
      expect(panel()).toHaveTextContent('Loyer estimé12,4 €/m²/mois')
      await userEvent.click(within(choice()).getByRole('button', { name: 'Meublé' }))
      await screen.findByText(/locations meublées seulement/)
      expect(panel()).toHaveTextContent('Loyer estimé—')
    })

    it('filters the rents, and forgets the filter on leaving them', async () => {
      const spy = stubApi({
        '/api/v1/map/communes': rents,
        '/api/v1/map/listings': () => ({ body: PINS }),
      })
      renderPage(<MapPage />)
      await userEvent.click(await screen.findByText('zoomer'))
      expect(screen.queryByRole('group', { name: 'Meublé ou non' })).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Location' }))
      expect(within(choice()).getByRole('button', { name: 'Tous' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      await screen.findByText('loyers de la zone mêlés.')
      await userEvent.click(screen.getByText('choisir Nancy'))
      const panel = () => screen.getByRole('complementary', { name: 'Commune : Nancy' })
      expect(within(panel()).getByText('Meublé').nextElementSibling).toHaveTextContent('18,2')
      expect(panel()).toHaveTextContent('6 annonces ne précisent pas : dans le total seulement.')
      // The zone's own count is the legend's to say, not the commune's.
      expect(panel()).not.toHaveTextContent('loyers de la zone mêlés')

      await userEvent.click(within(choice()).getByRole('button', { name: 'Non meublé' }))
      expect(await screen.findByText(/locations non meublées seulement/)).toBeVisible()
      expect(panel()).toHaveTextContent('un seul côté compté.')
      expect(within(panel()).queryByText('Meublé')).not.toBeInTheDocument()
      expect(
        within(panel()).getByRole('link', { name: 'Voir les annonces filtrées' }),
      ).toHaveAttribute('href', '/annonces?kind=for_rent&city=Nancy&furnished=false')
      const box = 'bbox=6.180%2C48.690%2C6.190%2C48.700'
      expect(sent(spy)).toContain(`GET /api/v1/map/communes?${box}&kind=for_rent&furnished=false`)
      expect(sent(spy)).toContain(`GET /api/v1/map/listings?${box}&kind=for_rent&furnished=false`)

      // Already there: the choice stays.
      await userEvent.click(screen.getByRole('button', { name: 'Location' }))
      expect(within(choice()).getByRole('button', { name: 'Non meublé' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      // As tall as the choices beside it, on a phone too.
      expect(within(choice()).getByRole('button', { name: 'Tous' }).className).toBe(
        screen.getByRole('button', { name: 'Vente' }).className,
      )
      expect(screen.getByRole('button', { name: 'Vente' })).toHaveClass('px-3', 'py-1')

      await userEvent.click(screen.getByRole('button', { name: 'Vente' }))
      expect(screen.queryByRole('group', { name: 'Meublé ou non' })).not.toBeInTheDocument()
      await userEvent.click(screen.getByRole('button', { name: 'Location' }))
      expect(within(choice()).getByRole('button', { name: 'Tous' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
      expect(sent(spy).filter((r) => /for_sale.*furnished/.test(r))).toEqual([])
    })

    it.each([
      ['a sale said furnished', { kind: 'for_sale', furnished: true }],
      ['a rental that does not say', { kind: 'for_rent' }],
    ])('leaves the market alone for %s, and has no filter to follow', async (_, filters) => {
      stubApi({
        '/api/v1/map/communes': rents,
        '/api/v1/listings/parse': () => ({
          body: { filters: { ...filters, city: 'Nancy', rooms_min: null }, chips: [] },
        }),
        '/api/v1/map/place': () => ({ body: { name: 'Nancy', bbox: [6.1, 48.6, 6.3, 48.8] } }),
      })
      renderPage(<MapPage />)
      await userEvent.click(await screen.findByText('bouger'))
      await userEvent.type(screen.getByRole('textbox'), 'T2 à Nancy{Enter}')
      await screen.findByText('Carte centrée sur Nancy.')
      expect(screen.getByRole('button', { name: 'Vente' })).toHaveAttribute('aria-pressed', 'true')
      await userEvent.click(screen.getByText('choisir Nancy'))
      expect(
        await screen.findByRole('link', { name: 'Voir les annonces de la commune' }),
      ).toHaveAttribute('href', '/annonces?kind=for_sale&city=Nancy')
    })

    it('turns to the furnished rents when the description asks for them', async () => {
      stubApi({
        '/api/v1/map/communes': rents,
        '/api/v1/listings/parse': () => ({
          body: { filters: { kind: 'for_rent', furnished: true, city: 'Nancy' }, chips: [] },
        }),
        '/api/v1/map/place': () => ({ body: { name: 'Nancy', bbox: [6.1, 48.6, 6.3, 48.8] } }),
      })
      renderPage(<MapPage />)
      await userEvent.click(await screen.findByText('bouger'))
      await userEvent.type(screen.getByRole('textbox'), 'T2 meublé à Nancy{Enter}')
      await screen.findByText('Carte centrée sur Nancy.')
      expect(within(choice()).getByRole('button', { name: 'Meublé' })).toHaveAttribute(
        'aria-pressed',
        'true',
      )
    })
  })

  it.each([
    [6.19, 48.7, true],
    [6.17, 48.7, false],
    [6.2, 48.7, false],
    [6.19, 48.68, false],
    [6.19, 48.71, false],
  ] as const)(
    'keeps a selected town without ads only within the new box (%s, %s)',
    async (lng, lat, inside) => {
      const empty = { ...MAP, communes: [], zone: null }
      stubApi({
        '/api/v1/map/communes': (url) => ({
          body: url.searchParams.get('bbox')?.startsWith('6.100')
            ? { ...MAP, communes: [{ ...NANCY, lng, lat }] }
            : empty,
        }),
        '/api/v1/map/listings': () => ({ body: PINS }),
      })
      renderPage(<MapPage />)
      await userEvent.click(await screen.findByText('bouger'))
      await screen.findByText(/240 ventes/)
      await userEvent.click(screen.getByText('choisir Nancy'))
      expect(screen.getByRole('complementary')).toHaveTextContent('Ventes en ligne12')
      await userEvent.click(screen.getByText('zoomer'))
      await vi.waitFor(() => expect(seen.props.data).toEqual(empty))
      if (inside) expect(screen.getByRole('complementary')).toHaveTextContent('Ventes en ligne0')
      else expect(screen.queryByRole('complementary')).toBeNull()
    },
  )

  it('ignores a click made while the map data is still on the way', async () => {
    const hold = holdReplies()
    stubApi({ '/api/v1/map/communes': hold.reply(MAP) })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByText('bouger'))
    await userEvent.click(screen.getByText('choisir Nancy'))
    expect(seen.props.selected).toBeNull()
    hold.release()
    await screen.findByText(/240 ventes/)
    expect(screen.queryByRole('complementary')).toBeNull()
  })

  it('switches market and basemap', async () => {
    const spy = stubApi({ 'GET /api/v1/map/communes': () => ({ body: MAP }) })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    expect(screen.getByRole('button', { name: 'Location' })).toHaveAttribute('aria-pressed', 'true')
    await vi.waitFor(() => expect(sent(spy).some((r) => r.endsWith('kind=for_rent'))).toBe(true))
    await userEvent.click(screen.getByRole('button', { name: '3D' }))
    expect(seen.props.base).toBe('3d')
    await userEvent.click(screen.getByRole('button', { name: 'Satellite' }))
    expect(seen.props.base).toBe('satellite')
  })

  it('centres the map on the town the description names', async () => {
    stubApi({
      'GET /api/v1/map/communes': () => ({ body: MAP }),
      'GET /api/v1/listings/parse': (url) => ({
        body: url.searchParams.get('text')?.includes('Atlantide')
          ? { filters: { q: 'atlantide' }, chips: [] }
          : { filters: { city: 'Nancy', property_type: 'house', rooms_min: 4 }, chips: [] },
      }),
      'GET /api/v1/map/place': () => ({
        body: { name: 'Nancy', bbox: [6.1, 48.6, 6.3, 48.8], lat: 48.69, lng: 6.18 },
      }),
    })
    renderPage(<MapPage />)
    const box = await screen.findByRole('textbox', { name: 'Décrire le bien' })
    await userEvent.type(box, 'maison 3 chambres à Nancy{Enter}')
    expect(await screen.findByText('Carte centrée sur Nancy.')).toBeInTheDocument()
    expect(seen.props.focus).toEqual([6.1, 48.6, 6.3, 48.8])
    await userEvent.click(screen.getByRole('button', { name: 'bouger' }))
    await userEvent.click(await screen.findByRole('button', { name: 'choisir Nancy' }))
    expect(await screen.findByText(/Total de la commune.*tous critères confondus/)).toBeVisible()
    // The description's other filters follow the user into the explorer.
    expect(await screen.findByRole('link', { name: /Voir les annonces filtrées/ })).toHaveAttribute(
      'href',
      '/annonces?property_type=house&rooms_min=4&kind=for_sale&city=Nancy',
    )
    await userEvent.clear(box)
    await userEvent.type(box, 'Atlantide{Enter}')
    expect(await screen.findByText(/Précisez une commune/)).toBeInTheDocument()
  })

  it('says when the town has no sales, the box is too wide or the data is down', async () => {
    let down = false
    stubApi({
      'GET /api/v1/map/communes': () =>
        down ? { status: 503, body: {} } : { body: { ...MAP, too_wide: true, zone: null } },
      'GET /api/v1/listings/parse': () => ({ body: { filters: { city: 'Nulle' }, chips: [] } }),
      'GET /api/v1/map/place': () => ({ status: 404, body: { detail: 'commune inconnue' } }),
    })
    const first = renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    expect(await screen.findByText(/^Vue par département/)).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: 'Décrire le bien' }), 'Nulle{Enter}')
    expect(
      await screen.findByText('Commune introuvable dans les ventes et annonces disponibles.'),
    ).toBeInTheDocument()
    first.unmount()
    down = true
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Données de prix indisponibles.')
  })

  it('pins the ads themselves once zoomed in, and opens the one clicked', async () => {
    const spy = stubApi({
      'GET /api/v1/map/communes': () => ({ body: MAP }),
      'GET /api/v1/map/listings': () => ({ body: PINS }),
    })
    const view = renderPage(<MapPage />)
    // A town's view: the commune bubbles, and no ad list asked for.
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    await screen.findByText(/2\s350 €\/m²/)
    expect(sent(spy).some((r) => r.includes('/map/listings'))).toBe(false)
    expect(seen.props.listings).toBeUndefined()

    await userEvent.click(screen.getByRole('button', { name: 'zoomer' }))
    await vi.waitFor(() => expect(seen.props.listings).toEqual(PINS))
    expect(sent(spy)).toContain(
      'GET /api/v1/map/listings?bbox=6.180%2C48.690%2C6.190%2C48.700&kind=for_sale',
    )
    // The prices stay painted under the pins.
    expect(sent(spy)).toContain(
      'GET /api/v1/map/communes?bbox=6.180%2C48.690%2C6.190%2C48.700&kind=for_sale',
    )
    expect(screen.getByRole('region', { name: 'Légende' })).toHaveTextContent(
      '2 annonces sur la carte, une épingle chacune.',
    )
    await userEvent.click(screen.getByRole('button', { name: 'ouvrir' }))
    expect(view.location.current).toBe('/annonces/ad%2F1')
  })

  it('goes back to the bubbles when zoomed out, and follows the market', async () => {
    const spy = stubApi({
      'GET /api/v1/map/communes': () => ({ body: MAP }),
      'GET /api/v1/map/listings': (url) => ({
        body: {
          ...PINS,
          listings: url.searchParams.get('kind') === 'for_rent' ? [] : PINS.listings,
        },
      }),
    })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'zoomer' }))
    await vi.waitFor(() => expect(seen.props.listings).toEqual(PINS))
    await userEvent.click(screen.getByRole('button', { name: 'Location' }))
    await vi.waitFor(() =>
      expect(sent(spy)).toContain(
        'GET /api/v1/map/listings?bbox=6.180%2C48.690%2C6.190%2C48.700&kind=for_rent',
      ),
    )
    await vi.waitFor(() => expect(seen.props.listings).toMatchObject({ listings: [] }))
    await userEvent.click(screen.getByRole('button', { name: 'bouger' }))
    await vi.waitFor(() => expect(seen.props.listings).toBeUndefined())
  })

  it('keeps the bubbles when the box is too wide to list, and says when pins are capped', async () => {
    let wide = true
    stubApi({
      'GET /api/v1/map/communes': () => ({ body: MAP }),
      'GET /api/v1/map/listings': () => ({
        body: wide
          ? { listings: [], total: 0, truncated: false, too_wide: true }
          : { ...PINS, total: 412, truncated: true },
      }),
    })
    const first = renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'zoomer' }))
    await screen.findByText(/2\s350 €\/m²/)
    expect(seen.props.listings).toBeUndefined()
    first.unmount()
    wide = false
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'zoomer' }))
    expect(
      await screen.findByText(
        'Les 2 annonces les plus récentes sur 412 sont épinglées : zoomez pour voir les autres.',
      ),
    ).toBeInTheDocument()
  })

  it('follows a drag before the release, one box at a time', async () => {
    const hold = holdReplies()
    let first = true
    const spy = stubApi({
      'GET /api/v1/map/communes': async () => {
        if (!first) return { body: MAP }
        first = false
        return hold.reply(MAP)()
      },
    })
    const asked = () => sent(spy).filter((r) => r.includes('/map/communes'))
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'glisser' }))
    // The drag's box goes after a moment, the hand still on the map.
    expect(asked()).toEqual([])
    await vi.waitFor(() =>
      expect(asked()).toEqual([
        'GET /api/v1/map/communes?bbox=6.200%2C48.600%2C6.400%2C48.800&kind=for_sale',
      ]),
    )
    // The next one waits for that one's answer, however long the drag goes on.
    await userEvent.click(screen.getByRole('button', { name: 'glisser encore' }))
    await new Promise((resolve) => setTimeout(resolve, 400))
    expect(asked()).toHaveLength(1)
    hold.release()
    await vi.waitFor(() =>
      expect(asked()).toEqual([
        'GET /api/v1/map/communes?bbox=6.200%2C48.600%2C6.400%2C48.800&kind=for_sale',
        'GET /api/v1/map/communes?bbox=6.300%2C48.600%2C6.500%2C48.800&kind=for_sale',
      ]),
    )
  })

  it('cancels the box the map has left, prices and ads alike', async () => {
    const hold = holdReplies()
    const signals = { communes: [] as AbortSignal[], listings: [] as AbortSignal[] }
    stubApi({
      'GET /api/v1/map/communes': async (_url, request) => {
        signals.communes.push(request.signal)
        return hold.reply(MAP)()
      },
      'GET /api/v1/map/listings': async (_url, request) => {
        signals.listings.push(request.signal)
        return hold.reply(PINS)()
      },
    })
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'zoomer' }))
    await vi.waitFor(() => expect(signals.listings).toHaveLength(1))
    expect(signals.communes[0]?.aborted).toBe(false)
    await userEvent.click(screen.getByRole('button', { name: 'bouger' }))
    await vi.waitFor(() => expect(signals.communes[0]?.aborted).toBe(true))
    expect(signals.listings[0]?.aborted).toBe(true)
    expect(signals.communes[1]?.aborted).toBe(false)
    hold.release()
  })

  it('shows the picture of France while the map loads, and says so offline', async () => {
    stubApi({ 'GET /api/v1/map/communes': () => ({ body: MAP }) })
    seen.pending = new Promise<never>(() => {})
    try {
      const view = renderPage(<MapPage />)
      expect(
        await screen.findByRole('status', { name: 'Chargement de la carte' }),
      ).toBeInTheDocument()
      expect(screen.queryByText('Carte indisponible hors connexion')).not.toBeInTheDocument()
      view.unmount()

      vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
      renderPage(<MapPage />)
      expect(await screen.findByText('Carte indisponible hors connexion')).toBeInTheDocument()
    } finally {
      seen.pending = undefined
      vi.restoreAllMocks()
    }
  })

  it('says when the map stops updating for want of a connection', () => {
    stubApi({ 'GET /api/v1/map/communes': () => ({ body: MAP }) })
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false)
    renderPage(<MapPage />)
    try {
      expect(
        screen.getByText('Hors connexion : la carte ne se met plus à jour'),
      ).toBeInTheDocument()
    } finally {
      vi.restoreAllMocks()
    }
  })
})
