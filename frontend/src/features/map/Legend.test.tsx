import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { CommunesMap } from '../../api/client'
import { SPLIT } from '../../test/mapFixtures'
import { Legend } from './Legend'

const LOADED: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [],
  departments: [],
  breaks: [2000, 2200, 2400, 2600, 2800],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
  caveats: [],
  zone: { communes: 2, departments: 0, sales: 240, ads: 1, median_ppsqm: 2350 },
}

describe('Legend', () => {
  it('names the market at both scales, even without a median', () => {
    const area = {
      ...LOADED,
      too_wide: true,
      zone: { ...LOADED.zone!, departments: 1, median_ppsqm: null },
    }
    const { rerender } = render(<Legend data={area} loading={false} />)
    const legend = screen.getByRole('region', { name: 'Légende' })
    expect(legend).toHaveTextContent('Prix de vente (€/m², ventes)')
    expect(legend).toHaveTextContent('— · 240 ventes')
    rerender(<Legend data={area} kind="for_rent" loading={false} />)
    expect(legend).toHaveTextContent('Loyers demandés (€/m²/mois)')
    expect(legend).toHaveTextContent('loyers par commune')
  })

  it('sets the furnished and unfurnished rents side by side, with what they mix', () => {
    const zone = { ...LOADED.zone!, rents: 20, median_ppsqm: 15, by_furnishing: SPLIT }
    const rents = { ...LOADED, zone, caveats: ['loyer toutes locations confondues'] }
    const { rerender } = render(<Legend data={rents} kind="for_rent" loading={false} />)
    const legend = screen.getByRole('region', { name: 'Légende' })
    expect(within(legend).getByText('Meublé').nextElementSibling).toHaveTextContent(
      /^18,2 €\/m²\/mois850 € \/mois12 annonces$/,
    )
    expect(within(legend).getByText('Non meublé').nextElementSibling).toHaveTextContent(
      'pas assez d’annonces2 annonces',
    )
    expect(within(legend).getByText('loyer toutes locations confondues.')).toBeVisible()

    // One side asked for: named, no split left, and its caveat even over an empty zone.
    const side = { ...rents, furnished: false, caveats: ['non meublées seules'] }
    rerender(
      <Legend
        data={{ ...side, zone: { ...zone, by_furnishing: null } }}
        kind="for_rent"
        loading={false}
      />,
    )
    expect(legend).toHaveTextContent('Loyers demandés (€/m²/mois) · non meublé · zone affichée')
    expect(within(legend).queryByText('Meublé')).not.toBeInTheDocument()
    rerender(<Legend data={{ ...side, zone: null }} kind="for_rent" loading={false} />)
    expect(legend).toHaveTextContent('Aucun loyer exploitable dans la zone.non meublées seules.')
  })

  it('shows a skeleton of its bar and lines while there is no zone to show', () => {
    render(<Legend loading />)
    expect(screen.getByRole('region', { name: 'Légende' })).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByRole('status', { name: 'Chargement de la légende' })).toBeInTheDocument()
    expect(screen.queryByText('Aucune vente dans la zone.')).not.toBeInTheDocument()
  })

  it('draws the zone and its six classes, without the skeleton, once loaded', () => {
    render(<Legend data={LOADED} loading={false} />)
    const legend = screen.getByRole('region', { name: 'Légende' })
    expect(legend).toHaveAttribute('aria-busy', 'false')
    expect(legend).toHaveTextContent('240 ventes · 2 communes · 1 annonce')
    expect(legend.textContent).not.toContain('  ')
    // French spacing (a narrow no-break space) made plain.
    const ranges = within(legend)
      .getAllByRole('listitem')
      .map((li) => li.textContent?.replace(/\s/g, ' '))
    expect(ranges).toEqual([
      '< 2 000 €/m²',
      '2 000 – 2 200 €/m²',
      '2 200 – 2 400 €/m²',
      '2 400 – 2 600 €/m²',
      '2 600 – 2 800 €/m²',
      '≥ 2 800 €/m²',
    ])
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('keeps the figures on screen while a new box loads over them', () => {
    render(<Legend data={LOADED} loading />)
    expect(screen.getByRole('region', { name: 'Légende' })).toHaveAttribute('aria-busy', 'true')
    expect(screen.getByText(/240 ventes/)).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('says so when a loaded zone has no sales', () => {
    render(<Legend data={{ ...LOADED, zone: null }} loading={false} />)
    expect(screen.getByText('Aucune vente dans la zone.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('sums up the départements and says how to reach the communes when the view is too wide', () => {
    const zone = { communes: 0, departments: 3, sales: 900, ads: 12, median_ppsqm: 3100 }
    render(<Legend data={{ ...LOADED, too_wide: true, zone }} loading={false} />)
    const legend = screen.getByRole('region', { name: 'Légende' })
    expect(legend).toHaveTextContent('3 100 €/m² · 900 ventes · 3 départements · 12 annonces')
    expect(within(legend).getAllByRole('listitem')).toHaveLength(6)
    expect(screen.getByText(/^Vue par département/)).toHaveTextContent(
      'Vue par département. Cliquez sur un département, ou zoomez, pour les prix par commune.',
    )
  })

  it('names its unit when a single one is priced: a commune, or a département', () => {
    const one = { ...LOADED, breaks: [] }
    const view = render(<Legend data={one} loading={false} />)
    expect(screen.getByRole('listitem')).toHaveTextContent('Une seule commune avec un prix')
    const zone = { communes: 0, departments: 1, sales: 30, ads: 0, median_ppsqm: 2400 }
    view.rerender(<Legend data={{ ...one, too_wide: true, zone }} loading={false} />)
    expect(screen.getByRole('listitem')).toHaveTextContent('Un seul département avec un prix')
    expect(screen.getByRole('region', { name: 'Légende' })).toHaveTextContent(
      '30 ventes · 1 département · 0 annonce',
    )
  })

  it('only says how to zoom in when the overview has nothing priced', () => {
    const zone = { communes: 0, departments: 0, sales: 0, ads: 0, median_ppsqm: null }
    render(<Legend data={{ ...LOADED, too_wide: true, zone }} loading={false} />)
    expect(screen.getByText(/^Vue par département/)).toBeInTheDocument()
    expect(screen.queryByText('Aucune vente dans la zone.')).not.toBeInTheDocument()
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })

  it('reads each view by its own units: communes, then départements', () => {
    const zone = { communes: 0, departments: 2, sales: 40, ads: 3, median_ppsqm: null }
    const view = render(<Legend data={{ ...LOADED, zone }} loading={false} />)
    expect(screen.getByText('Aucune vente dans la zone.')).toBeInTheDocument()
    expect(screen.queryByText(/^Vue par département/)).not.toBeInTheDocument()
    const flat = { ...zone, communes: 5, departments: 0 }
    view.rerender(<Legend data={{ ...LOADED, too_wide: true, zone: flat }} loading={false} />)
    expect(screen.queryAllByRole('listitem')).toHaveLength(0)
  })
})
