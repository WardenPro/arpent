import { screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CashflowBlock, CashflowItem } from '../../api/chats'
import type { ChatMessage } from '../../api/client'
import { CashflowBlockView } from './CashflowBlockView'
import { Messages } from './Messages'
import { eur, PCT, RATE, signed } from './money'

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
    yields: { gross_pct: 12.4, net_pct: 8.41, net_after_tax_pct: 5 },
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

function draw(block: CashflowBlock) {
  render(
    <MemoryRouter>
      <CashflowBlockView block={block} />
    </MemoryRouter>,
  )
  return screen.getByRole('region', { name: block.title })
}

/** Text with its non-breaking spaces read as spaces. */
const flat = (el: HTMLElement) => el.textContent?.replace(/\s+/g, ' ')

const article = (name: string) => screen.getByRole('article', { name })

/** A row of the month's table: its label, then its amount. */
function row(table: HTMLElement, label: RegExp) {
  const header = within(table).getByRole('rowheader', { name: label })
  return header.closest('tr')!.querySelector('td')!
}

/** The figure under a label of the three tiles. */
function tile(card: HTMLElement, label: string) {
  return within(card).getByText(label, { selector: 'dt' }).nextElementSibling as HTMLElement
}

describe('what the ad says and the result does not hold', () => {
  const roof =
    'Travaux annoncés, pas comptés ici : toiture (« Toiture à prévoir. »). Aucun montant donné : devis à demander.'

  it('says it above the figures, never folded under the month', () => {
    draw({ ...BLOCK, items: [item('Immeuble', 125, { checks: [roof, 'Local commercial.'] })] })
    const card = article('Immeuble')
    expect(within(card).getByText('À vérifier avant de s’y fier')).toBeVisible()
    const list = within(card).getByRole('list', { name: 'À vérifier' })
    expect(within(list).getAllByRole('listitem').map(flat)).toEqual([roof, 'Local commercial.'])
    expect(list.closest('details')).toBeNull()
    expect(
      list.compareDocumentPosition(within(card).getByText('Avant impôt', { selector: 'dt' })),
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  })

  it.each([undefined, []])('says nothing when there is nothing to check (%o)', (checks) => {
    draw({ ...BLOCK, items: [item('F2', 12, { checks })] })
    expect(screen.queryByText('À vérifier avant de s’y fier')).toBeNull()
  })
})

describe('what was read in the ad', () => {
  const said = [
    { what: '1 logement', quote: 'logement à l’étage' },
    { what: '1 local commercial', quote: 'Ancienne boulangerie' },
  ]

  it('names the facts at a glance, and their passages on a click', async () => {
    draw({ ...BLOCK, items: [item('Immeuble', 125, { said, checks: ['Toiture.'] })] })
    const card = article('Immeuble')
    const summary = within(card).getByText(/^Lu dans l’annonce/)
    expect(flat(summary)).toBe('Lu dans l’annonce : 1 logement, 1 local commercial')
    const quote = within(card).getByText('Ancienne boulangerie')
    expect(quote).not.toBeVisible()
    await userEvent.click(summary)
    expect(quote).toBeVisible()
    const list = within(card).getByRole('list', { name: 'Passages de l’annonce' })
    expect(within(list).getAllByRole('listitem').map(flat)).toEqual([
      '1 logement : logement à l’étage',
      '1 local commercial : Ancienne boulangerie',
    ])
    expect(
      summary.compareDocumentPosition(within(card).getByText('À vérifier avant de s’y fier')),
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
  })

  it.each([undefined, []])('says nothing when nothing was read (%o)', (none) => {
    draw({ ...BLOCK, items: [item('F2', 12, { said: none })] })
    expect(screen.queryByText(/^Lu dans l’annonce/)).toBeNull()
  })
})

describe('money', () => {
  it('writes amounts whole, a true minus first, and rates the French way', () => {
    expect(eur(-1274)).toBe('−1\u202f274\u00a0€')
    expect(eur(1.6)).toBe('2\u00a0€')
    expect(signed(106)).toBe('+106\u00a0€')
    expect(signed(0)).toBe('0\u00a0€')
    expect(PCT.format(5)).toBe('5,0')
    expect(PCT.format(8.46)).toBe('8,5')
    expect(RATE.format(3.456)).toBe('3,46')
  })
})

describe('CashflowBlockView', () => {
  it('leads each property with its cash-flow after tax, then what makes it', () => {
    const card = draw(BLOCK)
    expect(within(card).getByText(/^Première année, location nue/)).toBeInTheDocument()
    const first = article('F2 rue Danseuse')
    expect(within(first).getByText('−29 €', { selector: 'p' })).toHaveClass('text-red-500')
    expect(within(first).getByText(/après impôt · −348 €\/an/)).toBeInTheDocument()
    expect(within(first).getByRole('link', { name: 'F2 rue Danseuse' })).toHaveAttribute(
      'href',
      '/annonces/lbc%3A1',
    )
    expect(within(first).getByText('annonce : 460 € CC')).toHaveClass('block')
    expect(tile(first, 'Avant impôt')).toHaveTextContent('+106 €')
    expect(tile(first, 'Avant impôt')).toHaveClass('text-success-fg')
    expect(tile(first, 'Impôt')).toHaveTextContent('−135 €')
    expect(tile(first, 'Crédit')).toHaveTextContent('−229 €')
    expect(within(first).getByText(/^Rendement brut/).textContent).toBe(
      'Rendement brut 12,4 % · net 8,4 % · après impôt 5,0 %',
    )
    const second = article('F2 Langevin')
    expect(within(second).queryByRole('link')).toBeNull()
    expect(within(second).getByText('+12 €', { selector: 'p' })).toHaveClass('text-success-fg')
    expect(within(card).getByText(/Tranche d’imposition non donnée/)).toBeInTheDocument()
    expect(within(card).getByText('Hypothèses (1)')).toBeInTheDocument()
    expect(within(card).getByText('Vacance 1 mois par an.')).toBeInTheDocument()
  })

  it('details the month from the rent to the cash-flow after tax', () => {
    draw(BLOCK)
    const first = article('F2 rue Danseuse')
    const table = within(first).getByRole('table')
    expect(row(table, /^Loyer$/)).toHaveTextContent('+460 €')
    expect(row(table, /^Vacance et impayés$/)).toHaveTextContent('−51 €')
    const costs = within(table).getByText(/^par an :/)
    expect(costs.tagName).toBe('SPAN')
    expect(flat(costs)).toBe('par an : taxe foncière 460 €, assurance PNO 150 €, entretien 276 €')
    expect(row(table, /^Charges du propriétaire/)).toHaveTextContent('−74 €')
    expect(row(table, /^Mensualité du crédit/)).toHaveTextContent('−229 €')
    expect(within(table).getByText('43 826 € sur 25 ans à 3,45 %')).toBeInTheDocument()
    expect(row(table, /^Avant impôt$/)).toHaveTextContent('+106 €')
    expect(row(table, /^Avant impôt$/)).toHaveClass('text-success-fg')
    expect(row(table, /^Impôt et prélèvements sociaux$/)).toHaveTextContent('−135 €')
    expect(row(table, /^Après impôt$/)).toHaveTextContent('−29 €')
    expect(row(table, /^Après impôt$/)).toHaveClass('text-red-500')
    expect(within(first).getByText(/Taxe foncière 460 € par an/).tagName).toBe('LI')
  })

  it('names every owner cost, and says nothing of costs there are none of', () => {
    const all = { property_tax: 1, co_ownership: 2, insurance: 3, maintenance: 4, management: 5 }
    const none = { property_tax: 0, co_ownership: 0, insurance: 0, maintenance: 0, management: 0 }
    draw({
      ...BLOCK,
      items: [
        item('Tout', 1, { owner_costs_detail: all }),
        item('Rien', 0, { owner_costs_detail: none, assumptions: [] }),
      ],
      warnings: [],
      assumptions: [],
    })
    expect(flat(within(article('Tout')).getByText(/^par an :/))).toBe(
      'par an : taxe foncière 1 €, copropriété 2 €, assurance PNO 3 €, entretien 4 €, gestion 5 €',
    )
    const empty = article('Rien')
    expect(within(empty).queryByText(/^par an :/)).toBeNull()
    expect(
      within(empty).getByRole('rowheader', { name: 'Charges du propriétaire' }),
    ).toBeInTheDocument()
    // Nothing assumed for it alone: no list under its table. A break-even is not a loss.
    expect(within(empty).queryByRole('list')).toBeNull()
    expect(within(empty).getByText('0 €', { selector: 'p' })).toHaveClass('text-success-fg')
    // And nothing shared: neither the alerts nor the assumptions.
    expect(screen.queryByText(/Hypothèses/)).toBeNull()
    expect(screen.getByRole('region').querySelectorAll(':scope > ul')).toHaveLength(0)
  })

  it('marks the best one only when it is alone at the top and earns money', () => {
    draw({ ...BLOCK, items: [item('A', 12), item('B', 5), item('C', 5)] })
    expect(within(article('A')).getByText('Meilleur cash-flow')).toBeInTheDocument()
    expect(screen.getAllByText('Meilleur cash-flow')).toHaveLength(1)
  })

  it.each([
    ['a tie', [item('A', 5), item('B', 5)]],
    ['a single property', [item('A', 5)]],
    ['no property that earns', [item('A', 0), item('B', -38)]],
  ])('marks no best one when there is %s', (_, items) => {
    draw({ ...BLOCK, items })
    expect(screen.queryByText('Meilleur cash-flow')).toBeNull()
  })

  it.each([
    ['is drawn in the answer', BLOCK, 1],
    ['is not drawn for a block of a kind the page does not know', { type: 'map' }, 0],
  ])('%s', (_, block, cards) => {
    const answer: ChatMessage = {
      id: 2,
      role: 'assistant',
      content: 'Mon avis',
      tools: [],
      blocks: [block] as unknown as ChatMessage['blocks'],
      documents: [],
      stopped: false,
      created_at: 2,
    }
    render(
      <MemoryRouter>
        <Messages messages={[answer]} live={null} onOpenRight={vi.fn()} />
      </MemoryRouter>,
    )
    expect(screen.queryAllByRole('region', { name: 'Cash-flow des F2' })).toHaveLength(cards)
  })

  it('shows the property under every tax regime, the chosen one marked', () => {
    const regimes = [
      {
        regime: 'micro_foncier',
        short: 'nu micro',
        label: 'location nue, micro-foncier',
        chosen: false,
        available: false,
        income_tax: 250,
        cashflow_after_tax: -120,
      },
      {
        regime: 'reel',
        short: 'nu réel',
        label: 'location nue, régime réel',
        chosen: true,
        available: true,
        income_tax: 178,
        cashflow_after_tax: -149,
      },
      {
        regime: 'lmnp_reel',
        short: 'LMNP réel',
        label: 'meublé LMNP, régime réel',
        chosen: false,
        available: true,
        income_tax: 0,
        cashflow_after_tax: 29,
      },
    ]
    const card = draw({ ...BLOCK, items: [item('Immeuble', -149, { regimes })] })
    const line = within(card).getByText(/Après impôt selon le régime/)
    const flat = (t: string | null | undefined) => t?.replace(/\s/g, ' ')
    expect(flat(line.textContent)).toBe(
      flat(
        `Après impôt selon le régime : nu micro impossible ici · nu réel ${signed(-149)} · ` +
          `LMNP réel ${signed(29)}`,
      ),
    )
    const marked = line.querySelectorAll('strong[aria-current="true"]')
    expect(marked).toHaveLength(1)
    expect(flat(marked[0]?.textContent)).toBe(flat(signed(-149)))
    expect(marked[0]).toHaveClass('text-red-500', 'underline')
    const others = [...line.querySelectorAll('strong:not([aria-current])')]
    expect(others.map((e) => flat(e.textContent))).toEqual([flat(signed(29))])
    expect(others[0]?.className).toBe('tabular-nums text-success-fg')
    expect(marked[0]?.className).toBe('tabular-nums text-red-500 underline')
    expect(within(line).getByTitle('meublé LMNP, régime réel')).toBeInTheDocument()
  })

  it.each([
    ['stored before they were compared', undefined],
    ['with no regime at all', []],
  ])('says nothing of regimes for a card %s', (_, regimes) => {
    draw({ ...BLOCK, items: [item('A', 5, { regimes })] })
    expect(screen.queryByText(/selon le régime/)).toBeNull()
  })

  const regime = (short: string, rent: number | undefined, extra = {}) => ({
    regime: short,
    short,
    label: short,
    chosen: false,
    available: true,
    income_tax: 0,
    cashflow_after_tax: 10,
    rent_monthly: rent,
    rent_adjusted: false,
    ...extra,
  })
  const PREMIUM = {
    pct: 13.5,
    origin: 'national' as const,
    source: 'Observatoire des loyers',
    source_url: 'https://example.org/loyers',
    note: 'trop peu d’annonces dans la commune',
  }

  it('says the rent kept for each regime, the adjusted ones, the premium and its source', () => {
    const regimes = [
      regime('nu réel', 460, { chosen: true }),
      regime('LMNP réel', 522, { rent_adjusted: true, cashflow_after_tax: -5 }),
      regime('LMNP micro', 522, { rent_adjusted: true, available: false }),
    ]
    draw({
      ...BLOCK,
      items: [item('A', 5, { regimes, furnished: false, furnished_premium: PREMIUM })],
    })
    const table = screen.getByRole('table', { name: 'Après impôt selon le régime' })
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows.map((r) => [...r.children].map((c) => flat(c as HTMLElement)))).toEqual([
      ['nu réel (choisi)', '460 €', '+10 €'],
      ['LMNP réel', 'ajusté 522 €', '−5 €'],
      ['LMNP micro', 'ajusté 522 €', 'impossible ici'],
    ])
    expect(rows[0]).toHaveAttribute('aria-current', 'true')
    expect(rows[1]).not.toHaveAttribute('aria-current')
    const line = screen.getByText(/^Loyer d’un logement non meublé/)
    expect(flat(line)).toBe(
      'Loyer d’un logement non meublé ; ajusté pour les régimes du meublé. Prime du meublé : ' +
        '13,5 %, moyenne nationale (source : Observatoire des loyers).' +
        'trop peu d’annonces dans la commune',
    )
    expect(screen.getByText('trop peu d’annonces dans la commune')).toHaveClass('block')
    const link = within(line).getByRole('link', { name: 'Observatoire des loyers' })
    expect(link).toHaveAttribute('href', 'https://example.org/loyers')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
  })

  it.each([['javascript:alert(1)'], ['http://example.org'], [null]])(
    'never links a source that is not https: %s',
    (source_url) => {
      const regimes = [regime('nu réel', 400, { rent_adjusted: true })]
      const premium = { ...PREMIUM, origin: 'local' as const, source_url, note: null }
      draw({
        ...BLOCK,
        items: [item('A', 5, { regimes, furnished: true, furnished_premium: premium })],
      })
      const line = screen.getByText(/ajusté pour les régimes de location nue/)
      expect(line).toHaveTextContent('mesurée dans la commune (source : Observatoire des loyers).')
      expect(within(line).queryByRole('link')).toBeNull()
    },
  )

  it('leaves the rent blank for a regime without one', () => {
    draw({
      ...BLOCK,
      items: [item('A', 5, { regimes: [regime('nu réel', 460), regime('LMNP réel', undefined)] })],
    })
    const table = screen.getByRole('table', { name: 'Après impôt selon le régime' })
    const [, rent] = within(table).getByRole('row', { name: /LMNP/ }).children
    expect(rent).toBeEmptyDOMElement()
  })

  it('says a given premium without a source', () => {
    const regimes = [regime('nu réel', 400, { rent_adjusted: true })]
    const premium = { ...PREMIUM, origin: 'given' as const, source_url: null, note: null }
    draw({
      ...BLOCK,
      items: [item('A', 5, { regimes, furnished: true, furnished_premium: premium })],
    })
    const line = screen.getByText(/ajusté pour les régimes/)
    expect(line).toHaveTextContent('13,5 %, donnée avec le calcul.')
    expect(line).not.toHaveTextContent('source')
  })

  it('says an unknown state, a rent kept as is, and nothing on a card stored before', () => {
    const regimes = [regime('nu réel', 460)]
    draw({
      ...BLOCK,
      items: [
        item('Inconnu', 5, { regimes, furnished: null, furnished_premium: null }),
        item('Gardé', 4, { regimes, furnished: true, furnished_premium: PREMIUM }),
        item('Ancien', 3),
      ],
    })
    expect(article('Inconnu')).toHaveTextContent('État du logement inconnu : même loyer')
    expect(article('Inconnu')).not.toHaveTextContent('non meublé')
    expect(article('Gardé')).toHaveTextContent(
      'Loyer d’un logement meublé, le même pour tous les régimes.',
    )
    expect(article('Gardé')).not.toHaveTextContent('Prime du meublé')
    expect(article('Ancien')).not.toHaveTextContent(/meublé|État du logement/)
  })

  it('says the rent is excluding charges once charges were taken out of it', () => {
    const charged = item('F2', 5)
    charged.monthly = { ...charged.monthly, rent: 1280, rent_charges: 55 }
    const card = draw({ ...BLOCK, items: [charged, item('F2 bis', 3)] })
    const [first, second] = within(card).getAllByRole('article') as [HTMLElement, HTMLElement]
    expect(within(first).getByText(/loyer/).textContent?.replace(/\s/g, ' ')).toMatch(
      new RegExp(
        `loyer ${eur(1280).replace(/\s/g, ' ')} HC \\(\\+ ${eur(55).replace(/\s/g, ' ')} de charges\\)/mois`,
      ),
    )
    expect(within(second).getByText(/loyer/).textContent?.replace(/\s/g, ' ')).toBe(
      `${eur(44500)} · loyer ${eur(460)}/mois`.replace(/\s/g, ' '),
    )
  })

  it.each([
    [
      { cost: 20000, financed: true, tax: 'deducted' as const },
      'Travaux à l’achat 20 000 €, financés par le prêt, déduits des loyers la première année',
    ],
    [
      { cost: 15000, financed: false, tax: 'depreciated' as const },
      'Travaux à l’achat 15 000 €, payés comptant, amortis en LMNP au réel',
    ],
    [
      { cost: 900, financed: true, tax: 'none' as const },
      'Travaux à l’achat 900 €, financés par le prêt, sans effet sur l’impôt en micro',
    ],
  ])('says the works under the month: %o', (works, text) => {
    draw({ ...BLOCK, items: [item('Maison', 4, { works }), item('F2', 3)] })
    const line = within(article('Maison')).getByText(/^Travaux à l’achat/)
    expect(line.tagName).toBe('P')
    expect(line.closest('details')).not.toBeNull()
    expect(flat(line)).toBe(text)
    expect(within(article('F2')).queryByText(/Travaux/)).toBeNull()
  })

  it('calls a negative tax a saving on the other income', () => {
    const saving = item('Maison', 4)
    saving.monthly = { ...saving.monthly, income_tax: -268 }
    draw({ ...BLOCK, items: [saving, item('F2', 3)] })
    const table = within(article('Maison')).getByRole('table')
    expect(
      row(table, /^Économie d’impôt \(déficit imputé sur le revenu global\)$/),
    ).toHaveTextContent('+268 €')
    expect(within(table).queryByText(/prélèvements sociaux/)).toBeNull()
    const other = within(article('F2')).getByRole('table')
    expect(row(other, /^Impôt et prélèvements sociaux$/)).toHaveTextContent('−135 €')
    expect(within(other).queryByText(/Économie/)).toBeNull()
  })

  it('calls no tax at all a tax, not a saving', () => {
    const none = item('Maison', 4)
    none.monthly = { ...none.monthly, income_tax: 0 }
    draw({ ...BLOCK, items: [none] })
    const table = within(article('Maison')).getByRole('table')
    expect(row(table, /^Impôt et prélèvements sociaux$/)).toBeInTheDocument()
    expect(within(table).queryByText(/Économie/)).toBeNull()
  })

  it('lists the lots with where each rent comes from, and the words of the ad', () => {
    const lots: CashflowItem['lots'] = [
      {
        kind: 'logement',
        label: 'T2 (RDC)',
        rent_monthly: 300,
        charges_monthly: 0,
        source: 'annonce',
        quote: 'Au RDC : T2 de 45 m² loué 300 € HC.',
      },
      {
        kind: 'logement',
        label: 'T3 (2e étage)',
        rent_monthly: 585,
        charges_monthly: 40,
        source: 'estime',
        quote: null,
      },
      {
        kind: 'garage',
        label: '3 garages',
        rent_monthly: 150,
        charges_monthly: 0,
        source: 'utilisateur',
        quote: null,
      },
    ]
    const card = draw({ ...BLOCK, items: [item('Immeuble', 5, { lots }), item('F2', 3)] })
    const [first, second] = within(card).getAllByRole('article') as [HTMLElement, HTMLElement]
    const list = within(first).getByRole('list', { name: 'Loyers par lot' })
    const rows = within(list).getAllByRole('listitem')
    const flat = (t: string | null | undefined) => t?.replace(/\s/g, ' ')
    expect(rows.map((r) => flat(r.textContent))).toEqual([
      flat(`T2 (RDC)${eur(300)} HC annonceAu RDC : T2 de 45 m² loué 300 € HC.`),
      flat(`T3 (2e étage)${eur(585)} HC + ${eur(40)} ch. estimé`),
      flat(`3 garages${eur(150)} HC donné`),
    ])
    expect(within(rows[0] as HTMLElement).getByText('annonce')).toHaveClass('text-success-fg')
    expect(within(rows[1] as HTMLElement).getByText('estimé')).toHaveClass('text-accent-fg')
    expect(within(rows[2] as HTMLElement).getByText('donné')).toHaveClass('text-muted')
    expect(rows[0]?.querySelector('q')?.textContent).toBe('Au RDC : T2 de 45 m² loué 300 € HC.')
    expect(rows[1]?.querySelector('q')).toBeNull()
    expect(within(rows[1] as HTMLElement).queryByText(/ch\./)).not.toBeNull()
    expect(within(rows[0] as HTMLElement).queryByText(/ch\./)).toBeNull()
    expect(within(second).queryByRole('list', { name: 'Loyers par lot' })).toBeNull()
  })

  it('shows no lot list for an empty one', () => {
    const card = draw({ ...BLOCK, items: [item('Immeuble', 5, { lots: [] })] })
    expect(within(card).queryByRole('list', { name: 'Loyers par lot' })).toBeNull()
  })
})
