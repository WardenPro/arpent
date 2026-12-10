import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CommunesMap } from '../../api/client'
import { renderPage, sent, stubApi } from '../../test/utils'
import { MapPage } from './MapPage'

// MapLibre needs WebGL; the page is tested against a stand-in that exposes
// the props it receives and lets the test fire the map's callbacks.
const seen = vi.hoisted(() => ({ props: {} as Record<string, unknown> }))
vi.mock('./CommuneMap', () => ({
  default: (props: {
    onMove: (b: number[], z: number) => void
    onSelect: (code: string) => void
  }) => {
    seen.props = props
    return (
      <div>
        <button onClick={() => props.onMove([6.1, 48.6, 6.3, 48.8], 11)}>bouger</button>
        <button onClick={() => props.onSelect('54395')}>choisir Nancy</button>
      </div>
    )
  },
}))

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
  breaks: [2000, 2200, 2400, 2600, 2800],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
  zone: { communes: 2, sales: 240, ads: 1, median_ppsqm: 2350 },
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
    await userEvent.click(screen.getByRole('button', { name: 'choisir Nancy' }))
    const panel = screen.getByRole('complementary', { name: 'Commune : Nancy' })
    expect(within(panel).getByRole('link', { name: 'Voir les 12 annonces' })).toHaveAttribute(
      'href',
      '/annonces?kind=for_sale&city=Nancy',
    )
    await userEvent.click(within(panel).getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument()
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
    // The description's other filters follow the user into the explorer.
    expect(await screen.findByRole('link', { name: /Voir les 12 annonces/ })).toHaveAttribute(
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
    expect(await screen.findByText(/Zoomez sur une région/)).toBeInTheDocument()
    await userEvent.type(screen.getByRole('textbox', { name: 'Décrire le bien' }), 'Nulle{Enter}')
    expect(await screen.findByText('Aucune vente connue dans cette commune.')).toBeInTheDocument()
    first.unmount()
    down = true
    renderPage(<MapPage />)
    await userEvent.click(await screen.findByRole('button', { name: 'bouger' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Données de prix indisponibles.')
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
