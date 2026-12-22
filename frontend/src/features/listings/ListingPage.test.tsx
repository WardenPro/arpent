import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { makeCard, makeEnvirons, makeFavorite, renderPage, sent, stubApi } from '../../test/utils'
import { placeholderBackground } from '../../lib/placeholder'
import { ListingPage } from './ListingPage'
import type { Near } from './location'

// The map itself is MapLibre (see LocationMap.test): here, what it is given.
vi.mock('./LocationMap', () => ({
  default: (props: { lat: number; lng: number; places: Near[]; interactive: boolean }) => (
    <div data-testid={props.interactive ? 'large-map' : 'small-map'}>
      {[`${props.lat},${props.lng}`, ...props.places.map((p) => p.name)].join(' | ')}
    </div>
  ),
}))

const pois = {
  available: true,
  too_wide: false,
  truncated: false,
  places: [
    { kind: 'station', name: 'Cassis', lat: 43.21, lng: 5.6, levels: [] },
    { kind: 'station', name: 'La Ciotat', lat: 43.18, lng: 5.6, levels: [] },
    { kind: 'school', name: 'Lycée Lumière', lat: 43.171, lng: 5.6, levels: ['lycee'] },
  ],
}

const flat = {
  ...makeCard('a1', {
    images: ['https://img.leboncoin.fr/1.jpg', 'https://img.leboncoin.fr/2.jpg'],
    market: {
      decote_pct: 12.4,
      confidence: 'high',
      market: { median_ppsqm: 4500, p25_ppsqm: 4000, p75_ppsqm: 5100, n_sales: 37 },
    },
    bedrooms: 2,
    first_seen_at: 1_700_000_000,
    insee_code: '13028',
  }),
  description: 'Lumineux.\nProche plage.',
  department: '13',
  region: 'Provence-Alpes-Côte d’Azur',
  removed_at: 1_700_600_000,
  posted_at: 1_699_000_000,
  days_online: 18.5,
}

function page(path = '/annonces/a1') {
  return renderPage(<ListingPage />, { path, route: '/annonces/:id' })
}

describe('ListingPage', () => {
  it('shows the facts, the market evidence and records the view', async () => {
    let favorites: unknown[] = []
    const spy = stubApi({
      'GET /api/v1/me/favorites': () => ({ body: favorites }),
      'PUT /api/v1/me/favorites/a1': async (_u, req) => {
        favorites = [await req.json()]
        return { status: 204 }
      },
      '/api/v1/listings/a1': () => ({
        body: {
          listing: flat,
          cells: [
            { res: 8, cell: 'c8', n: 120, median_ppsqm: 4300 },
            { res: 99, n: 3, median_ppsqm: null },
          ],
          sales: [
            { date: '2024-03-01', price: 240000, surface: 60, ppsqm: 4000, dist_m: 120 },
            { date: '2023-01-01' },
          ],
          comparables: 'aucun',
        },
      }),
      '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
      '/api/v1/map/pois': () => ({ body: pois }),
    })
    page()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Appartement, 3 pièces, 63 m²' }),
    ).toBeInTheDocument()
    // Laid out by the room the page has; on its own page, clear of the phone's menu button.
    expect(screen.getByRole('article')).toHaveProperty(
      'className',
      '@container mx-auto flex max-w-[1600px] flex-col gap-6 px-4 sm:px-8 pb-6 pt-14 md:pt-6',
    )
    const columns = screen.getByRole('complementary', { name: 'Prix et localisation' })
    expect(columns.parentElement).toHaveProperty(
      'className',
      'grid grid-cols-1 gap-6 @5xl:grid-cols-[minmax(0,1fr)_minmax(400px,40%)] @5xl:grid-rows-[auto_auto_1fr] @5xl:gap-x-8 @7xl:grid-cols-[minmax(0,1fr)_minmax(480px,39%)]',
    )
    expect(screen.getByRole('link', { name: 'Annonces' })).toHaveProperty(
      'className',
      '-my-2 inline-flex items-center gap-1 py-2 text-sm text-muted hover:text-fg',
    )
    // The profile sits between what the ad states and the market's evidence.
    const profile = await screen.findByRole('region', { name: 'Profil du bien' })
    const facts = screen.getByRole('heading', { name: 'Caractéristiques' })
    const marketHeading = screen.getByRole('heading', { name: 'Marché' })
    expect(facts.compareDocumentPosition(profile)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(profile.compareDocumentPosition(marketHeading)).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(
      within(profile).getByRole('img', { name: /^Profil du bien, 8 axes notés sur 8/ }),
    ).toBeVisible()
    // Beside the photos: the price, the link to the ad, the map, the verdict.
    const aside = within(screen.getByRole('complementary', { name: 'Prix et localisation' }))
    expect(aside.getByText('250 000 €')).toBeInTheDocument()
    expect(aside.getByText('4 000 €/m²')).toBeInTheDocument()
    expect(aside.getByText('DPE')).toBeInTheDocument()
    expect(aside.getByRole('link', { name: /Voir l’annonce sur leboncoin/ })).toBeInTheDocument()
    expect(aside.getByText('12 % sous')).toBeInTheDocument()
    expect(aside.getByText('confiance haute')).toBeInTheDocument()
    expect(
      aside.getByRole('img', { name: /^Ce bien : 4.000 €\/m² ; médiane locale : 4.500 €\/m²$/ }),
    ).toBeInTheDocument()
    expect(aside.getByText(/de 4.000 à 5.100 €\/m²/)).toBeInTheDocument()
    // The band from p25 to p75, the median's tick, the ad's dot, and their two labels.
    const marks = [
      ...aside.getByRole('img', { name: /^Ce bien : / }).querySelectorAll<HTMLElement>('span'),
    ].map((m) => m.getAttribute('style'))
    expect(marks).toEqual([
      null,
      'left: 8%; width: 84%;',
      expect.stringMatching(/^left: 46\.18\d*%;$/),
      'left: 8%;',
      'left: clamp(3.5rem, 8%, 100% - 3.5rem);',
      expect.stringMatching(/^left: clamp\(3\.5rem, 46\.18\d*%, 100% - 3\.5rem\);$/),
    ])
    expect(aside.getByText('Opportunité, 12 % sous le marché').tagName).toBe('P')
    // The map: the ad, its nearest station (not the farther one) and school.
    const location = within(aside.getByRole('region', { name: 'Localisation' }))
    expect(await location.findByTestId('small-map')).toHaveTextContent(
      '43.17,5.6 | La Ciotat | Lycée Lumière',
    )
    const near = within(location.getByRole('list', { name: 'Gare et écoles les plus proches' }))
    expect(near.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Gare : La Ciotat1,1 km',
      'Lycée Lumière (lycée)111 m',
    ])
    expect(sent(spy).filter((r) => r.includes('/map/pois'))).toEqual([
      // About 8 km each way, widened by the query's own margin.
      expect.stringMatching(/^GET \/api\/v1\/map\/pois\?bbox=5\.47/),
    ])
    expect(screen.queryByTestId('large-map')).not.toBeInTheDocument()
    await userEvent.click(location.getByRole('button', { name: 'Agrandir la carte' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Localisation · La Ciotat (13600)' }))
    expect(await dialog.findByTestId('large-map')).toHaveTextContent('La Ciotat | Lycée Lumière')
    await userEvent.click(dialog.getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByTestId('large-map')).not.toBeInTheDocument()
    expect(screen.getByText('Opportunité, 12 % sous le marché')).toBeInTheDocument()
    expect(screen.getByText('12 % sous')).toBeInTheDocument()
    expect(aside.getByText(/37 références/)).toBeInTheDocument()
    expect(screen.getByText('Voisinage (~0,7 km²)')).toBeInTheDocument()
    expect(screen.getByText('H3 99')).toBeInTheDocument()
    // The sales, each against the ad: its own line first, then the gap of each.
    const sales = screen.getByRole('table', { name: 'Ventes comparables à proximité' })
    const lines = within(sales)
      .getAllByRole('row')
      .map((r) =>
        within(r)
          .queryAllByRole('cell')
          .map((c) => c.textContent.replace(/[\u202f\u00a0]/g, ' ')),
      )
    expect(
      within(sales)
        .getAllByRole('columnheader')
        .map((h) => h.textContent),
    ).toEqual(['Vente', 'Distance', 'Surface', 'Prix', '€/m²', 'Écart avec ce bien'])
    expect(
      within(sales)
        .getAllByRole('columnheader')
        .map((h) => h.className),
    ).toEqual([
      'font-normal ',
      'font-normal text-right',
      'font-normal text-right',
      'font-normal text-right',
      'font-normal text-right',
      'font-normal ',
    ])
    // A lone figure sits mid-strip; a sale without a €/m² has the ad's tick and no dot.
    expect(strips()).toEqual([['left: 50%;', 'left: 50%;'], ['left: 50%;']])
    expect(screen.getByText(/€\/m² de ce bien/)).toBeInTheDocument()
    expect(lines.slice(1)).toEqual([
      ['Ce bien · en vente', '—', '63 m²', '250 000 €', '4 000 €/m²', 'repère'],
      ['mars 2024', '120 m', '60 m²', '240 000 €', '4 000 €/m²', '0 %'],
      ['janv. 2023', '—', '—', 'Prix non communiqué', '—', '—'],
    ])
    expect(screen.getByText(/1 vente affichée · médiane de cet échantillon/)).toHaveTextContent(
      '1 vente affichée · médiane de cet échantillon 4 000 €/m² · ce bien est au même niveau',
    )
    expect(screen.getByText('Chambres').nextSibling).toHaveTextContent('2')
    // Stored with the ad, shown on its page only.
    expect(screen.getByText('Département').nextSibling).toHaveTextContent('13')
    expect(screen.getByText('Région').nextSibling).toHaveTextContent('Provence-Alpes-Côte d’Azur')
    expect(screen.getByText('Code INSEE de la commune').nextSibling).toHaveTextContent('13028')
    expect(screen.getByText('Retirée du site le').nextSibling).toHaveTextContent('2023')
    // The site's publication date replaces our first sighting, and the time it stayed up.
    expect(screen.getByText('Publiée le').nextSibling).toHaveTextContent('2023')
    expect(screen.queryByText('Publiée ou vue pour la première fois')).not.toBeInTheDocument()
    expect(screen.getByText('Restée en ligne').nextSibling).toHaveTextContent('19 jours')
    // What is around it, loaded on its own.
    expect(await screen.findByRole('region', { name: 'Risques (Géorisques)' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Transports à proximité' })).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Écoles à proximité' })).toBeInTheDocument()
    expect(screen.getByText('Lycée Lumière')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /Voir l’annonce sur leboncoin/ })).toHaveAttribute(
      'rel',
      'noopener noreferrer',
    )
    expect(screen.getByText(/Proche plage/)).toBeInTheDocument()
    // The top line carries the app's mark at its right end (shown on a phone only).
    expect(screen.getByRole('link', { name: 'Arpent, accueil' })).toHaveAttribute('href', '/')
    await userEvent.click(screen.getByRole('button', { name: 'Photo 2 sur 2' }))
    expect(screen.getByRole('button', { name: 'Photo 2 sur 2' })).toHaveAttribute(
      'aria-current',
      'true',
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Ajouter aux favoris' }))
    expect(await screen.findByRole('button', { name: 'Retirer des favoris' })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    expect(favorites).toEqual([
      expect.objectContaining({
        id: 'a1',
        image: 'https://img.leboncoin.fr/1.jpg',
        kind: 'for_sale',
      }),
    ])
    // Viewed once, not once per render or refetch.
    expect(sent(spy).filter((r) => r === 'PUT /api/v1/me/recent/a1')).toHaveLength(1)
  })

  it('shows and edits the stage and the note of a favourite', async () => {
    let favorite = makeFavorite('a1', { stage: 'visit', note: 'Demander les charges' })
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [favorite] }),
      'PATCH /api/v1/me/favorites/a1': async (_u, req) => {
        favorite = { ...favorite, ...((await req.json()) as object) }
        return { body: favorite }
      },
      '/api/v1/listings/a1': () => ({ body: { listing: flat, cells: [], sales: [] } }),
    })
    page()
    const block = within(await screen.findByRole('region', { name: 'Suivi de ce favori' }))
    expect(block.getByText('Demander les charges')).toBeInTheDocument()
    await userEvent.selectOptions(block.getByRole('combobox'), 'Offre')
    await waitFor(() => expect(favorite.stage).toBe('offer'))
    await userEvent.click(block.getByRole('button', { name: /^Modifier le suivi/ }))
    await userEvent.type(block.getByLabelText('Note, visible de vous seul'), ' !')
    await userEvent.tab()
    await waitFor(() => expect(favorite.note).toBe('Demander les charges !'))
  })

  it('has no follow-up on an ad that is not a favourite', async () => {
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [makeFavorite('autre')] }),
      '/api/v1/listings/a1': () => ({ body: { listing: flat, cells: [], sales: [] } }),
    })
    page()
    expect(await screen.findByRole('button', { name: 'Ajouter aux favoris' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Suivi de ce favori' })).not.toBeInTheDocument()
  })

  it('shows a car with its comparables and no unsafe link', async () => {
    const spy = stubApi({
      '/api/v1/listings/c1': () => ({
        body: {
          listing: {
            ...makeCard('c1', {
              kind: 'car',
              brand: 'Peugeot',
              model: '208',
              year: 2019,
              mileage_km: 45000,
              url: 'javascript:alert(1)',
              dpe: null,
              first_seen_at: 1_700_000_000,
            }),
            vehicle_type: 'Citadine',
            // Still online, and no publication date from the site.
            days_online: 3.2,
            market: { decote_pct: -8, market: { expected_price: 12000, n: 14 } },
          },
          comparables: [
            { id: 'c2', title: '208 Allure', price: 11500, year: 2018, mileage_km: 60000 },
            { title: 'x' },
          ],
        },
      }),
    })
    page('/annonces/c1')
    expect(
      await screen.findByRole('heading', { level: 1, name: /Peugeot 208, 2019/ }),
    ).toBeInTheDocument()
    expect(screen.getByText('8 % au-dessus')).toBeInTheDocument()
    expect(screen.getByText('Prix attendu')).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Véhicules comparables' })
    expect(within(table).getByText('208 Allure')).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Voir l’annonce/ })).not.toBeInTheDocument()
    // Neither a DPE nor a deal to announce: no line for them under the price.
    const aside = screen.getByRole('complementary', { name: 'Prix et localisation' })
    expect([...aside.children].map((c) => c.tagName)).toEqual(['DIV', 'SECTION'])
    expect(screen.getByText('Marque')).toBeInTheDocument()
    expect(screen.getByText('Type de véhicule').nextSibling).toHaveTextContent('Citadine')
    expect(screen.getByText('Publiée ou vue pour la première fois').nextSibling).toHaveTextContent(
      '2023',
    )
    expect(screen.queryByText('Publiée le')).not.toBeInTheDocument()
    expect(screen.getByText('En ligne depuis').nextSibling).toHaveTextContent('3 jours')
    expect(screen.queryByText('Restée en ligne')).not.toBeInTheDocument()
    // Schools and flood zones say nothing about a car: not even asked.
    expect(screen.queryByRole('region', { name: 'Risques (Géorisques)' })).not.toBeInTheDocument()
    expect(sent(spy).some((r) => r.includes('/environs'))).toBe(false)
    // Nor does a profile whose axes are mostly the surroundings.
    expect(screen.queryByRole('region', { name: 'Profil du bien' })).not.toBeInTheDocument()
    // Nor does a map of stations and schools.
    expect(screen.queryByRole('region', { name: 'Localisation' })).not.toBeInTheDocument()
    expect(sent(spy).some((r) => r.includes('/map/pois'))).toBe(false)
    // A car has no €/m² to place among sales.
    expect(screen.queryByText('Où se situe ce prix')).not.toBeInTheDocument()
  })

  /** Of each sale's strip: where the ad's tick is, then the sale's dot. */
  function strips() {
    const table = screen.getByRole('table', { name: 'Ventes comparables à proximité' })
    return within(table)
      .getAllByRole('row')
      .slice(2)
      .map((r) => [...r.querySelectorAll('[style]')].map((m) => m.getAttribute('style')))
  }

  const gaps = () =>
    within(screen.getByRole('table', { name: 'Ventes comparables à proximité' }))
      .getAllByRole('row')
      .slice(2)
      .map((r) => within(r).getAllByRole('cell').at(-1)!.textContent)

  it.each(['Viager', 'Prix symbolique', 'Demande d’achat'])(
    'reports %s without a deal badge, a comparison or a loan request',
    async (price_warning) => {
      const listing = { ...flat, price: 1, price_per_sqm: null, market: null, price_warning }
      const spy = stubApi({
        '/api/v1/listings/a1': () => ({
          body: {
            listing,
            sales: [{ price: 250000, surface: 50, ppsqm: 5000 }],
          },
        }),
        '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
        '/api/v1/map/pois': () => ({ body: pois }),
      })
      page()
      const warning = await screen.findByText(/montant non comparable/)
      expect(warning).toHaveTextContent(price_warning)
      expect(screen.queryByText(/sous le marché|ce bien est|Opportunité/)).toBeNull()
      expect(screen.queryByLabelText('Position sur le marché')).toBeNull()
      expect(sent(spy).some((r) => r.includes('/budget'))).toBe(false)
    },
  )

  it('says how far each sale is from the ad, above or below', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: flat,
          sales: [{ ppsqm: 4400 }, { ppsqm: 4840 }, { ppsqm: 3600 }, { ppsqm: 5000 }],
        },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    expect(gaps()).toEqual(['+10 %', '+21 %', '−10 %', '+25 %'])
    // One scale for the table, from the cheapest sale to the dearest.
    expect(strips()).toEqual([
      ['left: 32%;', 'left: 56%;'],
      ['left: 32%;', expect.stringMatching(/^left: 82\.4\d*%;$/)],
      ['left: 32%;', 'left: 8%;'],
      ['left: 32%;', 'left: 92%;'],
    ])
    // An even count: the median is the mean of the two middle sales.
    expect(screen.getByText(/4 ventes affichées · médiane de cet échantillon/)).toHaveTextContent(
      /^4 ventes affichées · médiane de cet échantillon 4.620 €\/m² · ce bien est 13 % en dessous$/,
    )
  })

  it('says when the ad is priced above the sales around it', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: { listing: flat, sales: [{ ppsqm: 3000 }, { ppsqm: 3200 }, { ppsqm: 3900 }] },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    expect(screen.getByText(/3 ventes affichées · médiane de cet échantillon/)).toHaveTextContent(
      /^3 ventes affichées · médiane de cet échantillon 3.200 €\/m² · ce bien est 25 % au-dessus$/,
    )
    // The ad is on the scale too: dearer than every sale, it is the far end.
    expect(strips().map((s) => s[0])).toEqual(['left: 92%;', 'left: 92%;', 'left: 92%;'])
  })

  it('shows fifteen sales at most, and no median when none has a €/m²', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: { ...flat, surface: null },
          sales: Array.from({ length: 16 }, () => ({ date: '2024-05-17T00:00:00' })),
        },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    const rows = within(
      screen.getByRole('table', { name: 'Ventes comparables à proximité' }),
    ).getAllByRole('row')
    expect(rows).toHaveLength(17)
    expect(within(rows[1]!).getAllByRole('cell')[2]).toHaveTextContent(/^—$/)
    expect(within(rows[2]!).getAllByRole('cell')[0]).toHaveTextContent(/^mai 2024$/)
    expect(screen.queryByText(/ventes? affichées? · médiane/)).not.toBeInTheDocument()
  })

  it('shows the price at every scale when no sale is known around the ad', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: { ...flat, description: null, market: null },
          cells: [{ res: 8, cell: 'c8', n: 120, median_ppsqm: 4300 }],
        },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    expect(screen.getByRole('heading', { name: 'Marché' })).toBeInTheDocument()
    const scales = screen.getByRole('table', { name: /^Prix de vente au m²/ })
    expect(
      within(scales)
        .getAllByRole('columnheader')
        .map((h) => h.className),
    ).toEqual(['font-normal ', 'font-normal ', 'font-normal '])
    expect(
      screen.queryByRole('table', { name: 'Ventes comparables à proximité' }),
    ).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Description' })).not.toBeInTheDocument()
    // A DPE alone still shows, with no deal announced beside it.
    const aside = screen.getByRole('complementary', { name: 'Prix et localisation' })
    expect(within(aside).getByText('DPE')).toBeInTheDocument()
    expect(aside.querySelector('p.text-success-fg')).toBeNull()
  })

  it('announces a deal on an ad without a DPE', async () => {
    stubApi({ '/api/v1/listings/a1': () => ({ body: { listing: { ...flat, dpe: null } } }) })
    page()
    await screen.findByRole('heading', { level: 1 })
    const aside = within(screen.getByRole('complementary', { name: 'Prix et localisation' }))
    expect(aside.getByText('Opportunité, 12 % sous le marché')).toBeInTheDocument()
    expect(aside.queryByText('DPE')).not.toBeInTheDocument()
  })

  it.each(['median_ppsqm', 'p25_ppsqm', 'p75_ppsqm'])(
    'places the price among the sales only with all three marks: without %s, none',
    async (missing) => {
      const market = { ...flat.market!, market: { ...flat.market!.market, [missing]: null } }
      stubApi({ '/api/v1/listings/a1': () => ({ body: { listing: { ...flat, market } } }) })
      page()
      await screen.findByRole('heading', { level: 1 })
      expect(screen.getByRole('region', { name: 'Position sur le marché' })).toBeInTheDocument()
      expect(screen.queryByText('Où se situe ce prix')).not.toBeInTheDocument()
    },
  )

  it.each([
    ['latitude', { lat: null }],
    ['longitude', { lng: null }],
  ])('maps nothing for an ad without a %s', async (_name, gone) => {
    const spy = stubApi({
      '/api/v1/listings/a1': () => ({ body: { listing: { ...flat, ...gone } } }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    expect(screen.queryByRole('region', { name: 'Localisation' })).not.toBeInTheDocument()
    expect(sent(spy).some((r) => r.includes('/map/pois'))).toBe(false)
  })

  it('lists the sales alone when the ad has no price per m² to compare', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: { ...flat, price_per_sqm: null },
          sales: [{ date: 'inconnue', ppsqm: 4400 }, {}],
        },
      }),
    })
    page()
    const sales = within(
      await screen.findByRole('table', { name: 'Ventes comparables à proximité' }),
    )
    expect(sales.getAllByRole('columnheader')).toHaveLength(5)
    expect(sales.getAllByRole('row').map((r) => within(r).queryAllByRole('cell').length)).toEqual([
      0, 5, 5,
    ])
    expect(sales.queryByText(/Ce bien/)).not.toBeInTheDocument()
    expect(sales.getByText('inconnue')).toBeInTheDocument()
    expect(screen.getByText(/1 vente affichée · médiane de cet échantillon/)).toHaveTextContent(
      /^1 vente affichée · médiane de cet échantillon 4.400 €\/m²$/,
    )
    expect(screen.queryByText(/€\/m² de ce bien/)).not.toBeInTheDocument()
  })

  it('opens a sale on the sales and the price per m², with no rents to switch to', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: { listing: flat, sales: [{ date: '2024-01-01', ppsqm: 4400 }] },
      }),
    })
    page()
    expect(await screen.findByRole('heading', { name: 'Marché' })).toBeInTheDocument()
    expect(
      screen.getByRole('table', { name: 'Ventes comparables à proximité' }),
    ).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: 'Prix affichés' })).not.toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Loyers aux alentours' })).not.toBeInTheDocument()
  })

  it('opens every rental on its rents, even after the sales of another one', async () => {
    const rental = (id: string) => () => ({
      body: {
        listing: { ...flat, id, kind: 'for_rent', price: 900, market: null },
        sales: [{ date: '2024-01-01', ppsqm: 4400 }],
        rents: { summaries: [], nearby: [] },
      },
    })
    stubApi({
      '/api/v1/listings/a1': rental('a1'),
      '/api/v1/listings/a2': rental('a2'),
    })
    renderPage(
      <>
        <Link to="/annonces/a2">suivante</Link>
        <ListingPage />
      </>,
      { path: '/annonces/a1', route: '/annonces/:id' },
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Ventes et prix au m²' }))
    expect(screen.getByRole('heading', { name: 'Marché' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('link', { name: 'suivante' }))
    expect(await screen.findByRole('region', { name: 'Loyers aux alentours' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Marché' })).not.toBeInTheDocument()
  })

  it('shows a rental the rents around, and the sales at a click', async () => {
    const spy = stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: { ...flat, kind: 'for_rent', price: 900, market: null, lat: null, lng: null },
          sales: [{ date: '2024-01-01', ppsqm: 4400 }],
          cells: [{ res: 8, cell: 'c8', n: 120, median_ppsqm: 4300 }],
          rents: {
            summaries: [
              {
                scope: 'department',
                name: '13',
                n: 9,
                median: 1000,
                by_furnishing: { furnished: { n: 0 }, unfurnished: { n: 0 } },
              },
            ],
          },
        },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    const rents = screen.getByRole('region', { name: 'Loyers aux alentours' })
    expect(rents).toHaveTextContent('Ce bien est 10 % sous le loyer médian')
    expect(screen.queryByRole('heading', { name: 'Marché' })).not.toBeInTheDocument()
    expect(rents).not.toHaveTextContent('m²')
    const views = within(screen.getByRole('group', { name: 'Prix affichés' }))
    const rentsView = views.getByRole('button', { name: 'Loyers' })
    const salesView = views.getByRole('button', { name: 'Ventes et prix au m²' })
    expect(rentsView).toHaveAttribute('aria-pressed', 'true')
    expect(salesView).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(salesView)
    expect(salesView).toHaveAttribute('aria-pressed', 'true')
    expect(rentsView).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('heading', { name: 'Marché' })).toBeInTheDocument()
    expect(rents).not.toBeInTheDocument()
    const sales = screen.getByRole('table', { name: 'Ventes comparables à proximité' })
    expect(within(sales).queryByText(/Ce bien/)).not.toBeInTheDocument()
    await userEvent.click(rentsView)
    expect(screen.getByRole('region', { name: 'Loyers aux alentours' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Marché' })).not.toBeInTheDocument()
    const price = screen.getByText(/^900 €/)
    expect(price.parentElement).toHaveTextContent(/^900 € \/mois$/)
    expect(screen.queryByRole('region', { name: 'Localisation' })).not.toBeInTheDocument()
    expect(sent(spy).some((r) => r.includes('/map/pois'))).toBe(false)
  })

  it('shows the ad alone on its map when no station or school is known around it', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({ body: { listing: { ...flat, market: null } } }),
      '/api/v1/map/pois': () => ({ body: { ...pois, places: [] } }),
    })
    page()
    const location = within(await screen.findByRole('region', { name: 'Localisation' }))
    expect(await location.findByTestId('small-map')).toHaveTextContent(/^43\.17,5\.6$/)
    expect(location.queryByRole('list')).not.toBeInTheDocument()
    // No market position: no verdict, and no « Marché » without sales to show.
    expect(screen.queryByRole('region', { name: 'Position sur le marché' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Marché' })).not.toBeInTheDocument()
  })

  it('keeps the whole ad on screen when its surroundings fail to load', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({ body: { listing: flat } }),
      '/api/v1/listings/a1/environs': () => ({ status: 503, body: { detail: 'x' } }),
    })
    page()
    expect(
      await screen.findByText('Risques et lieux à proximité indisponibles pour le moment.'),
    ).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 1 })).toBeInTheDocument()
    expect(screen.getByText('Caractéristiques')).toBeInTheDocument()
    expect(screen.getByText(/Proche plage/)).toBeInTheDocument()
  })

  it('puts the offer and the budget with the content, between the facts and the market', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: { listing: flat, cells: [{ res: 8, cell: 'c8', n: 120, median_ppsqm: 4300 }] },
      }),
      '/api/v1/listings/a1/budget': () => ({
        body: {
          listing_id: 'a1',
          kind: 'rent',
          rent: { rent: 250000, income_multiple: 3, income_required: 750000 },
        },
      }),
    })
    page()
    const budget = await screen.findByRole('region', { name: 'Budget' })
    // Not in the price column: a form there would scroll inside a pinned panel.
    expect(screen.getByRole('complementary')).not.toContainElement(budget)
    const order = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
    expect(order.slice(order.indexOf('Description'), order.indexOf('Marché') + 1)).toEqual([
      'Description',
      'Caractéristiques',
      'Prix d’offre conseillé',
      'Budget',
      'Profil du bien',
      'Marché',
    ])
  })

  it('says when the ad is gone or the data is down', async () => {
    stubApi({
      '/api/v1/listings/zz': () => ({ status: 404, body: { detail: 'annonce introuvable' } }),
    })
    const missing = page('/annonces/zz')
    expect(await screen.findByRole('heading', { name: 'Annonce introuvable' })).toBeInTheDocument()
    missing.unmount()
    stubApi({ '/api/v1/listings/zz': () => ({ status: 503, body: {} }) })
    page('/annonces/zz')
    expect(await screen.findByRole('heading', { name: 'Annonce indisponible' })).toBeInTheDocument()
  })

  it('keeps the page’s shape while the ad loads', () => {
    stubApi({ '/api/v1/listings/a1': () => new Promise<never>(() => {}) })
    page()
    expect(screen.getByRole('status', { name: 'Chargement de l’annonce' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.getByRole('link', { name: 'Annonces' })).toHaveAttribute('href', '/annonces')
    expect(
      screen.getByRole('status', { name: 'Chargement de l’annonce' }).parentElement,
    ).toHaveProperty('className', 'mx-auto flex max-w-[1600px] flex-col gap-6 px-4 sm:px-8 py-6')
  })

  it('shows a stand-in in the hero when the ad has no photo', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({ body: { listing: makeCard('a1', { images: [] }) } }),
    })
    page()
    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Pas de photo' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Photos' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Agrandir la photo' })).not.toBeInTheDocument()
  })

  it('opens the large photo in full screen, and comes back to the last one seen', async () => {
    stubApi({ '/api/v1/listings/a1': () => ({ body: { listing: flat } }) })
    page()
    const enlarge = await screen.findByRole('button', { name: 'Agrandir la photo' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    // The icon that says so is decorative, and part of the button: a click on it opens too.
    const icon = enlarge.querySelector('svg')!
    expect(icon).toHaveAttribute('aria-hidden', 'true')
    await userEvent.click(icon)
    const viewer = within(screen.getByRole('dialog', { name: 'Photos en plein écran' }))
    expect(viewer.getByText('1 / 2')).toBeInTheDocument()
    await userEvent.click(viewer.getByRole('button', { name: 'Photo suivante' }))
    expect(viewer.getByRole('img', { name: 'Photo 2 sur 2' })).toHaveAttribute(
      'src',
      '/api/v1/img?u=https%3A%2F%2Fimg.leboncoin.fr%2F2.jpg',
    )
    const focus = vi.spyOn(enlarge, 'focus')
    await userEvent.click(viewer.getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(enlarge).toHaveFocus()
    // Without moving the page under the reader.
    expect(focus).toHaveBeenLastCalledWith({ preventScroll: true })
    expect(screen.getByRole('img', { name: 'Appartement a1' })).toHaveAttribute(
      'src',
      '/api/v1/img?u=https%3A%2F%2Fimg.leboncoin.fr%2F2.jpg',
    )
    expect(screen.getByRole('button', { name: 'Photo 2 sur 2' })).toHaveAttribute(
      'aria-current',
      'true',
    )
  })

  it.each([
    ['a furnished rental', { kind: 'for_rent', furnished: true }, 'Meublé'],
    ['a sale known unfurnished', { kind: 'for_sale', furnished: false }, 'Non meublé'],
    ['an ad that does not say', { kind: 'for_rent', furnished: null }, null],
    ['a car', { kind: 'car', furnished: true }, null],
  ])('says whether the home is furnished: %s', async (_, extra, label) => {
    const listing = { ...flat, dpe: null, ...extra }
    stubApi({ '/api/v1/listings/a1': () => ({ body: { listing } }) })
    page()
    const aside = within(await screen.findByRole('complementary', { name: 'Prix et localisation' }))
    if (label) expect(aside.getByText(label)).toBeInTheDocument()
    else expect(aside.queryByText(/^(Non m|M)eublé$/)).not.toBeInTheDocument()
  })

  it('turns a photo that fails to load into a stand-in, in the hero or a thumbnail', async () => {
    stubApi({ '/api/v1/listings/a1': () => ({ body: { listing: flat } }) })
    page()
    await screen.findByRole('heading', { level: 1 })
    // The gallery's own pictures, not the app's mark on the top line.
    const photos = () => screen.getByRole('region', { name: 'Photos' }).querySelectorAll('img')
    expect(photos()).toHaveLength(3)
    fireEvent.error(photos()[2]!)
    expect(photos()).toHaveLength(2)
    fireEvent.error(photos()[0]!)
    expect(photos()).toHaveLength(1)
    // In the colour of this ad's first photo.
    const probe = document.createElement('i')
    probe.style.background = placeholderBackground('a1-0')
    const hero = screen.getByRole('img', { name: 'Appartement a1' })
    expect(hero.style.background).toBe(probe.style.background)
  })

  it('leaves the photo of an ad without a title unnamed, rather than making a name up', async () => {
    stubApi({ '/api/v1/listings/a1': () => ({ body: { listing: { ...flat, title: null } } }) })
    page()
    const gallery = await screen.findByRole('region', { name: 'Photos' })
    expect(gallery.querySelector('img')).toHaveAttribute('alt', '')
  })

  it('shows the price history above the market, for a car as for a flat', async () => {
    const price_history = [
      { observed_at: 1_700_000_000, price: 260000, last_observed_at: 1_700_400_000 },
      { observed_at: 1_700_432_000, price: 250000, last_observed_at: 1_700_864_000 },
    ]
    stubApi({
      '/api/v1/listings/a1': () => ({
        body: {
          listing: { ...flat, kind: 'car' },
          price_history,
          comparables: [{ id: 'c1', title: 'Clio', price: 9000, year: 2019, mileage_km: 40000 }],
        },
      }),
    })
    page()
    await screen.findByRole('heading', { level: 1 })
    expect(screen.getByText(/1 baisse en 10 jours/)).toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Description',
      'Caractéristiques',
      'Historique du prix',
      'Marché',
    ])
  })
})
