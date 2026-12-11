import { fireEvent, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { makeCard, makeEnvirons, renderPage, sent, stubApi } from '../../test/utils'
import { ListingPage } from './ListingPage'

const flat = {
  ...makeCard('a1', {
    images: ['https://img.leboncoin.fr/1.jpg', 'https://img.leboncoin.fr/2.jpg'],
    market: {
      decote_pct: 12.4,
      confidence: 'haute',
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
        },
      }),
      '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
    })
    page()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Appartement, 3 pièces, 63 m²' }),
    ).toBeInTheDocument()
    expect(screen.getByText('Opportunité, 12 % sous le marché')).toBeInTheDocument()
    expect(screen.getByText('12 % sous')).toBeInTheDocument()
    expect(screen.getByText(/37 références/)).toBeInTheDocument()
    expect(screen.getByText('Voisinage (~0,7 km²)')).toBeInTheDocument()
    expect(screen.getByText('H3 99')).toBeInTheDocument()
    expect(
      screen.getByRole('table', { name: 'Ventes comparables à proximité' }),
    ).toBeInTheDocument()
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
    expect(screen.getByRole('link', { name: 'Annonces' })).toBeInTheDocument()
  })

  it('shows a stand-in in the hero when the ad has no photo', async () => {
    stubApi({
      '/api/v1/listings/a1': () => ({ body: { listing: makeCard('a1', { images: [] }) } }),
    })
    page()
    expect(await screen.findByRole('heading', { level: 1 })).toBeInTheDocument()
    expect(screen.getByRole('img', { name: 'Pas de photo' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Photos' })).not.toBeInTheDocument()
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
    expect(screen.getByRole('img', { name: 'Appartement a1' })).toBeInTheDocument()
  })
})
