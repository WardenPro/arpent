import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { CommunesMap } from '../../../api/client'
import { padBbox, type SectionsMap } from '../../../api/map'
import { SPLIT } from '../../../test/mapFixtures'
import { sent, stubApi } from '../../../test/utils'
import { fromCommunes, fromSections, useChoropleth, type Choropleth } from './choropleth'
import { boundsOf } from './geo'
import { PriceRamp } from './PriceRamp'
import { ZoneCard } from './ZoneCard'

const COMMUNES: CommunesMap = {
  type: 'FeatureCollection',
  features: [{ type: 'Feature', id: 'c1', properties: { value: 3200 }, geometry: null }],
  communes: [],
  departments: [],
  breaks: [2000, 2500, 3000, 3500, 4000],
  too_wide: false,
  truncated: true,
  value_kind: 'weighted_cell_medians',
  caveats: [],
  zone: { communes: 7, departments: 0, sales: 1, ads: 3, median_ppsqm: 2950 },
}

describe('choropleth source', () => {
  it('turns the commune map into what the explorer map and legend read', () => {
    const c = fromCommunes(COMMUNES)
    expect(c).toEqual({
      source: 'commune',
      unit: ['commune', 'communes'],
      geojson: { type: 'FeatureCollection', features: COMMUNES.features },
      breaks: COMMUNES.breaks,
      zone: { medianPpsqm: 2950, sales: 1, units: 7 },
      caveats: [],
      rents: new Map(),
      tooWide: false,
      truncated: true,
    })
    expect(fromCommunes({ ...COMMUNES, zone: null, too_wide: true }).zone).toBeNull()
    expect(
      fromCommunes({ ...COMMUNES, zone: { ...COMMUNES.zone!, median_ppsqm: null } }).zone,
    ).toMatchObject({ medianPpsqm: null })
  })
})

it('keeps the furnished split of the zone and of each commune, for the legend and the card', () => {
  const commune = { code_commune: '54395', sales: 0, ads: 20, lat: 48.7, lng: 6.2 }
  const rents = fromCommunes({
    ...COMMUNES,
    furnished: null,
    caveats: ['loyers mêlés'],
    communes: [
      { ...commune, rents: 20, by_furnishing: SPLIT },
      { ...commune, code_commune: '54547' },
    ],
    zone: { ...COMMUNES.zone!, rents: 20, by_furnishing: SPLIT },
  })
  expect(rents.furnished).toBeUndefined()
  expect(fromCommunes({ ...COMMUNES, furnished: true }).furnished).toBe(true)
  expect(rents.rents).toEqual(new Map([['54395', { rents: 20, split: SPLIT }]]))
  const { rerender } = render(
    <PriceRamp data={rents} kind="for_rent" loading={false} error={false} />,
  )
  expect(screen.getByText('Meublé').nextElementSibling).toHaveTextContent('12 annonces')
  expect(screen.getByText('Non meublé').nextElementSibling).toHaveTextContent('pas assez')
  expect(screen.getByText('loyers mêlés.')).toBeVisible()
  rerender(
    <PriceRamp
      data={{ ...rents, furnished: true }}
      kind="for_rent"
      loading={false}
      error={false}
    />,
  )
  expect(screen.getByRole('region')).toHaveTextContent('(€/m²/mois) · meublé · par commune')

  const zone = {
    source: 'commune' as const,
    label: 'Nancy',
    code: '54395',
    value: 15,
    rents: rents.rents?.get('54395'),
  }
  const card = { zone, codes: [], max: 4, onCompare: () => {}, onClose: () => {} }
  rerender(<ZoneCard {...card} rental />)
  expect(screen.getByText('Meublé').nextElementSibling).toHaveTextContent('18,2')
  expect(screen.getByText(/^6 annonces ne précisent pas/)).toBeVisible()
})

it('names the zone without inventing a missing sale price', () => {
  const zone = { source: 'commune' as const, label: 'Nancy', code: '54395', value: null }
  render(<ZoneCard zone={zone} codes={[]} max={4} onCompare={() => {}} onClose={() => {}} />)
  expect(screen.getByText('Pas de médiane')).toBeVisible()
})

describe('section source', () => {
  const feature = (code: string, value: number | null, sales: number) => ({
    type: 'Feature',
    id: code,
    geometry: null,
    properties: { code, label: `Nancy · section ${code.slice(-2)}`, value, sales },
  })
  const SECTIONS: SectionsMap = {
    type: 'FeatureCollection',
    features: [
      feature('54395000AB', 2600, 10),
      feature('54395000AC', 2200, 25),
      feature('54395000AD', 3000, 5),
      feature('54395000AE', null, 0),
    ],
    breaks: [2400, 2800],
    kind: 'all',
    too_wide: false,
    truncated: false,
    available: true,
    value_kind: 'section_median',
  }

  it('sums up the zone itself: the median of the sales, over the sections on screen', () => {
    expect(fromSections(SECTIONS)).toEqual({
      source: 'section',
      unit: ['section', 'sections'],
      geojson: { type: 'FeatureCollection', features: SECTIONS.features },
      breaks: [2400, 2800],
      // 25 of the 40 sales sit at 2 200 €/m²: more than half.
      zone: { medianPpsqm: 2200, sales: 40, units: 4 },
      tooWide: false,
      truncated: false,
    })
  })

  it('has no zone without sections, and no median without sales', () => {
    expect(fromSections({ ...SECTIONS, features: [], too_wide: true })).toMatchObject({
      zone: null,
      tooWide: true,
    })
    const unpriced = fromSections({ ...SECTIONS, features: [feature('54395000AE', null, 0)] })
    expect(unpriced.zone).toEqual({ medianPpsqm: null, sales: 0, units: 1 })
  })

  it('names its unit in the legend', () => {
    render(<PriceRamp data={fromSections(SECTIONS)} loading={false} error={false} />)
    const legend = screen.getByRole('region', { name: 'Légende des prix' })
    expect(legend).toHaveTextContent(/prix de vente \(€\/m², ventes\) · par section/i)
    expect(legend).toHaveTextContent(/2\s200\s€\/m²\s·\s40 ventes · 4 sections/)
  })
})

describe('PriceRamp', () => {
  const data = fromCommunes(COMMUNES)
  const legend = () => screen.getByRole('region', { name: 'Légende des prix' })

  it('shows the ramp, its five cut points and the zone, ranges spelled out for readers', () => {
    render(<PriceRamp data={data} loading={false} error={false} />)
    expect(legend()).toHaveTextContent(/2\s950\s€\/m²\s·\s1 vente · 7 communes/)
    const items = within(legend()).getAllByRole('listitem', { hidden: true })
    expect(items.map((li) => li.textContent?.replace(/\s/g, ' '))).toEqual([
      'moins de 2 000 €/m²',
      '2 000 à 2 500 €/m²',
      '2 500 à 3 000 €/m²',
      '3 000 à 3 500 €/m²',
      '3 500 à 4 000 €/m²',
      '4 000 €/m² et plus',
    ])
  })

  it('keeps decimal rent boundaries and distinguishes an empty zone from an unknown median', () => {
    const area = {
      ...data,
      breaks: [11.25, 16.75],
      zone: { units: 1, sales: 0, rents: 1, medianPpsqm: null },
    }
    const { rerender } = render(
      <PriceRamp data={area} kind="for_rent" loading={false} error={false} />,
    )
    expect(legend()).toHaveTextContent('11,25 à 16,75 €/m²/mois')
    expect(legend()).toHaveTextContent('— · 1 loyer · 1 commune')
    rerender(
      <PriceRamp data={{ ...area, breaks: [] }} kind="for_rent" loading={false} error={false} />,
    )
    expect(legend()).toHaveTextContent('Aucun loyer exploitable dans la zone.')
    rerender(<PriceRamp data={area} loading={false} error={false} />)
    expect(legend()).toHaveTextContent('11 à 17 €/m²')
  })

  it('has a single colour for a single priced unit', () => {
    const one: Choropleth = {
      ...data,
      breaks: [],
      zone: { medianPpsqm: 2400, sales: 12, units: 1 },
    }
    render(<PriceRamp data={one} loading={false} error={false} />)
    expect(within(legend()).getAllByRole('listitem', { hidden: true })).toHaveLength(1)
    expect(legend()).toHaveTextContent('Un seul prix dans la zone')
    expect(legend()).toHaveTextContent('12 ventes · 1 commune')
  })

  it('says why nothing is painted', () => {
    const { rerender } = render(<PriceRamp data={undefined} loading error={false} />)
    expect(legend()).toHaveTextContent('Prix de vente (€/m², ventes) · zone affichée')
    expect(legend()).toHaveTextContent('Chargement des prix…')
    expect(legend()).toHaveAttribute('aria-busy', 'true')
    rerender(<PriceRamp data={{ ...data, tooWide: true }} loading={false} error={false} />)
    expect(legend()).toHaveTextContent('Zoomez sur une région pour afficher les prix.')
    rerender(<PriceRamp data={{ ...data, zone: null }} loading={false} error={false} />)
    expect(legend()).toHaveTextContent('Aucune vente dans la zone.')
    rerender(<PriceRamp data={data} loading={false} error />)
    expect(legend()).toHaveTextContent('Données de prix indisponibles.')
  })
})

describe('boxes', () => {
  it('frames the located ads, and nothing without one', () => {
    expect(boundsOf([])).toBeNull()
    expect(boundsOf([{ lat: null, lng: 2 }, { lat: 48 }])).toBeNull()
    expect(
      boundsOf([
        { lat: 48.5, lng: 6.1 },
        { lat: null, lng: null },
        { lat: 43.2, lng: 5.6 },
        { lat: 48.9, lng: 2.3 },
      ]),
    ).toEqual([2.3, 43.2, 6.1, 48.9])
    expect(boundsOf([{ lat: 1, lng: 2 }])).toEqual([2, 1, 2, 1])
  })

  it('asks for pins a margin wider than the screen', () => {
    expect(padBbox([0, 40, 10, 50])).toEqual([-1.5, 38.5, 11.5, 51.5])
    expect(padBbox([0, 0, 2, 2], 0)).toEqual([0, 0, 2, 2])
  })
})

it('asks for the prices of the source that paints, not of the other', async () => {
  const spy = stubApi({
    '/api/v1/map/sections': () => ({ status: 503, body: {} }),
    '/api/v1/map/communes': () => ({ body: COMMUNES }),
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const { result } = renderHook(
    () => useChoropleth([6.1, 48.6, 6.2, 48.7], 'for_sale', 'section'),
    {
      wrapper: ({ children }) => (
        <QueryClientProvider client={client}>{children}</QueryClientProvider>
      ),
    },
  )
  await waitFor(() => expect(result.current.error).toBe(true))
  expect(sent(spy).some((r) => r.includes('/map/sections'))).toBe(true)
  expect(sent(spy).filter((r) => r.includes('/map/communes'))).toEqual([])
})
