import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { CashflowBlock, CashflowItem } from '../../api/chats'
import { renderPage } from '../../test/utils'
import { CashflowBlockView } from './CashflowBlockView'
import { eur, signed } from './money'

function item(label: string, after: number, extra: Partial<CashflowItem> = {}): CashflowItem {
  return {
    label,
    listing_id: null,
    price: 44500,
    monthly: {
      rent: 460,
      rent_collected: 409,
      owner_costs: 74,
      loan_payment: 229,
      cashflow_before_tax: 106,
      income_tax: 135,
      cashflow_after_tax: after,
    },
    annual: { cashflow_before_tax: 1274, cashflow_after_tax: after * 12, income_tax: 1622 },
    owner_costs_detail: {
      property_tax: 460,
      co_ownership: 0,
      insurance: 150,
      management: 0,
      maintenance: 276,
    },
    loan: { amount: 43826, monthly_payment: 229, rate_pct: 3.45, years: 25 },
    yields: { gross_pct: 12.4, net_pct: 8.41, net_after_tax_pct: 5.02 },
    assumptions: ['Taxe foncière 460 € par an (hypothèse par défaut).'],
    warnings: [],
    ...extra,
  }
}

const BLOCK: CashflowBlock = {
  type: 'cashflow',
  title: 'Cash-flow des F2',
  regime: 'location nue, micro-foncier (abattement 30 %)',
  items: [
    item('F2 rue Danseuse', -29, { listing_id: 'lbc:1', rent_note: 'annonce : 460 € CC' }),
    item('F2 Langevin', 12),
  ],
  assumptions: ['Vacance 1 mois par an.'],
  warnings: ['Tranche d’imposition non donnée : 30 % retenue, à confirmer.'],
}

describe('CashflowBlockView', () => {
  it('formats amounts by their sign', () => {
    expect(eur(-1274)).toBe('−1\u202f274\u00a0€')
    expect(signed(106)).toBe('+106\u00a0€')
    expect(signed(0)).toBe('0\u00a0€')
  })

  it('leads each property with its cash-flow after tax, the best one marked', () => {
    renderPage(<CashflowBlockView block={BLOCK} />)
    const card = screen.getByRole('region', { name: 'Cash-flow des F2' })
    expect(within(card).getByText(/Première année, location nue/)).toBeInTheDocument()
    const [first, second] = within(card).getAllByRole('article')
    expect(within(first!).getAllByText('−29 €')[0]).toHaveClass('text-red-500')
    expect(within(first!).getByRole('link', { name: 'F2 rue Danseuse' })).toHaveAttribute(
      'href',
      '/annonces/lbc%3A1',
    )
    expect(within(first!).getByText('annonce : 460 € CC')).toBeInTheDocument()
    expect(within(first!).queryByText('Meilleur cash-flow')).toBeNull()
    expect(within(second!).getAllByText('+12 €')[0]).toHaveClass('text-success-fg')
    expect(within(second!).getByText('Meilleur cash-flow')).toBeInTheDocument()
    expect(within(card).getByText(/Tranche d’imposition non donnée/)).toBeInTheDocument()
  })

  it('keeps the detail and the assumptions one click away', async () => {
    renderPage(<CashflowBlockView block={BLOCK} />)
    const [first] = screen.getAllByRole('article')
    await userEvent.click(within(first!).getByText('Détail du mois'))
    const table = within(first!).getByRole('table')
    expect(within(table).getByRole('rowheader', { name: /Vacance et impayés/ })).toBeVisible()
    expect(within(table).getByText('−51 €')).toBeInTheDocument()
    expect(within(table).getByText(/taxe foncière 460/)).toBeInTheDocument()
    expect(within(table).getByText(/sur 25 ans à 3,45 %/)).toBeInTheDocument()
    expect(within(first!).getByText(/Taxe foncière 460 € par an/)).toBeInTheDocument()
    await userEvent.click(screen.getByText('Hypothèses (1)'))
    expect(screen.getByText('Vacance 1 mois par an.')).toBeVisible()
  })

  it.each([
    ['a tie', [item('A', 5), item('B', 5)]],
    ['a single property', [item('A', 5)]],
    ['no property that earns', [item('A', -29), item('B', -38)]],
  ])('marks no best one when there is %s', (_, items) => {
    renderPage(<CashflowBlockView block={{ ...BLOCK, items }} />)
    expect(screen.queryByText('Meilleur cash-flow')).toBeNull()
  })
})
