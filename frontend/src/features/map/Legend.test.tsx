import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { CommunesMap } from '../../api/client'
import { Legend } from './Legend'

const LOADED: CommunesMap = {
  type: 'FeatureCollection',
  features: [],
  communes: [],
  breaks: [2000, 2200, 2400, 2600, 2800],
  too_wide: false,
  truncated: false,
  value_kind: 'weighted_cell_medians',
  zone: { communes: 2, sales: 240, ads: 1, median_ppsqm: 2350 },
}

describe('Legend', () => {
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
    expect(within(legend).getAllByRole('listitem')).toHaveLength(6)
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

  it('asks for a smaller area, rather than a skeleton, when the view is too wide', () => {
    render(<Legend data={{ ...LOADED, too_wide: true, zone: null }} loading />)
    expect(screen.getByText(/Zoomez sur une région/)).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
