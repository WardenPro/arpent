import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { render } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { CashflowBlock, CashflowItem } from '../../api/chats'
import type { ChatMessage } from '../../api/client'
import { CashflowBlockView } from './CashflowBlockView'
import { Messages } from './Messages'
import { eur, PCT, RATE, signed, tone } from './money'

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
  return screen.getByRole('group', { name: block.title })
}

/** A card with this one property, its details open; what they hold. */
async function details(extra: Partial<CashflowItem> = {}, block: Partial<CashflowBlock> = {}) {
  draw({ ...BLOCK, ...block, items: [{ ...item('F2', 60), ...extra }] })
  await userEvent.click(screen.getByRole('button', { name: 'Détails de F2' }))
  return article('F2')
}

/** What a subject of the details holds, once opened. */
async function subject(name: string) {
  const summary = screen.getByText(name, { selector: 'summary' })
  const held = summary.nextElementSibling as HTMLElement
  expect(held).not.toBeVisible()
  await userEvent.click(summary)
  expect(held).toBeVisible()
  return held
}

const subjects = () =>
  screen.queryAllByText(/./, { selector: 'summary' }).map((s) => s.firstChild?.textContent)

/** Text with its non-breaking spaces read as spaces. */
const flat = (el: Element | null | undefined) => el?.textContent?.replace(/\s+/g, ' ')
const texts = (els: Iterable<Element>) => [...els].map(flat)
const lines = (list: HTMLElement) => texts(within(list).getAllByRole('listitem'))
const rows = (table: HTMLElement) =>
  within(table)
    .getAllByRole('row')
    .map((r) => texts(r.children))

const article = (name: string) => screen.getByRole('article', { name })

describe('money', () => {
  it('writes amounts whole, a true minus first, and rates the French way', () => {
    expect(eur(-1274)).toBe('−1\u202f274\u00a0€')
    expect(eur(1.6)).toBe('2\u00a0€')
    expect(signed(106)).toBe('+106\u00a0€')
    expect(signed(0)).toBe('0\u00a0€')
    expect(PCT.format(5)).toBe('5,0')
    expect(PCT.format(8.46)).toBe('8,5')
    expect(RATE.format(3.456)).toBe('3,46')
    expect([tone(-1), tone(0), tone(1)]).toEqual([
      'text-danger-fg',
      'text-success-fg',
      'text-success-fg',
    ])
  })
})

describe('one property, at a glance', () => {
  it('says what is left each month and what it means, and no other figure', () => {
    const card = draw({ ...BLOCK, items: [item('F2', -29, { listing_id: 'lbc:1' })] })
    expect(flat(card)).toBe('F2−29 € par moisLe bien se paie presque tout seul.Détails de F2')
    expect(within(card).getByText('−29 €', { selector: 'p' })).toHaveClass('text-danger-fg')
    expect(within(card).getByRole('link', { name: 'F2' })).toHaveAttribute(
      'href',
      '/annonces/lbc%3A1',
    )
    expect(within(card).getByRole('heading', { level: 2, name: 'F2' })).toBeVisible()
  })

  it.each([
    [51, 'Le bien vous rapporte de l’argent.', 'text-success-fg'],
    [50, 'Le bien se paie tout seul, sans plus.', 'text-success-fg'],
    [0, 'Le bien se paie tout seul, sans plus.', 'text-success-fg'],
    [-1, 'Le bien se paie presque tout seul.', 'text-danger-fg'],
    [-50, 'Le bien se paie presque tout seul.', 'text-danger-fg'],
    [-51, 'Le bien vous coûte de l’argent.', 'text-danger-fg'],
  ])('%i € a month: %s', (after, words, colour) => {
    const card = draw({ ...BLOCK, items: [item('F2', after)] })
    expect(within(card).getByText(words)).toBeVisible()
    expect(within(card).getByText(/par mois/).parentElement).toHaveClass(colour)
    expect(within(card).queryByRole('link')).toBeNull()
  })

  it.each([
    ['the short words', { to_check: ['devis de toiture', 'loyers estimés'], checks: ['x'] }],
    ['a card stored before them', { checks: ['Travaux annoncés, pas comptés ici.'] }],
    ['nothing to check', { checks: [] }],
    ['nothing said of it', {}],
  ])('says what to check: %s', (_, extra) => {
    const card = draw({ ...BLOCK, items: [item('F2', 60, extra)] })
    const said = {
      'the short words': 'À vérifier : devis de toiture, loyers estimés.',
      'a card stored before them': 'À vérifier : voir les détails.',
    }[_]
    expect(flat(within(card).queryByText('À vérifier :')?.parentElement)).toBe(said)
  })

  it('says it when the figures are the person’s', async () => {
    const card = await details({ changes: ['loyer 650 €/mois (au lieu de 700 €/mois)'] })
    expect(within(card).getByText('Calculé avec vos chiffres.')).toBeVisible()
    await subject('Ce que vous avez changé')
    expect(lines(screen.getByRole('list', { name: 'Vos chiffres' }))).toEqual([
      'loyer 650 €/mois (au lieu de 700 €/mois)',
    ])
  })

  it.each([[undefined], [[]]])('says nothing of figures nobody changed (%o)', async (changes) => {
    await details({ changes })
    expect(screen.queryByText('Calculé avec vos chiffres.')).toBeNull()
    expect(subjects()).not.toContain('Ce que vous avez changé')
  })
})

describe('the details', () => {
  it('open and close on their button', async () => {
    const card = await details()
    const button = within(card).getByRole('button', { name: 'Masquer les détails de F2' })
    expect(button).toHaveAttribute('aria-expanded', 'true')
    const panel = document.getElementById(button.getAttribute('aria-controls')!)!
    expect(panel).toContainElement(screen.getByRole('table', { name: 'Le mois, en moyenne' }))
    await userEvent.click(button)
    expect(panel).not.toBeInTheDocument()
    const closed = within(card).getByRole('button', { name: 'Détails de F2' })
    expect(closed).toHaveAttribute('aria-expanded', 'false')
  })

  it('say the month in five lines, down to the card’s own figure', async () => {
    await details({ monthly: { ...item('', 0).monthly, cashflow_after_tax: -29 } })
    const month = screen.getByRole('table', { name: 'Le mois, en moyenne' })
    expect(rows(month)).toEqual([
      ['Loyer', '+460 €'],
      ['Crédit', '−229 €'],
      ['Charges et mois vides', '−125 €'],
      ['Impôt', '−135 €'],
      ['Il vous reste', '−29 €'],
    ])
    expect(within(month).getByText('−29 €')).toHaveClass('text-danger-fg')
  })

  it.each([
    [-268, 'Économie d’impôt', '+268 €'],
    [0, 'Impôt', '0 €'],
  ])('call a tax of %i € « %s »', async (income_tax, name, amount) => {
    await details({ monthly: { ...item('', 0).monthly, income_tax } })
    expect(rows(screen.getByRole('table', { name: 'Le mois, en moyenne' }))[3]).toEqual([
      name,
      amount,
    ])
  })

  it('name their subjects, closed, and only those they have', async () => {
    const first = await details({}, { warnings: [], assumptions: [] })
    expect(subjects()).toEqual(['Le loyer', 'Tous les chiffres', 'Les hypothèses du calcul'])
    expect(first.querySelectorAll('details[open]')).toHaveLength(0)
  })

  it('name every subject, what to check first', async () => {
    await details({
      changes: ['x'],
      checks: ['Travaux.'],
      said: [{ what: '1 logement', quote: 'un T2' }],
      lots: [LOT],
      regimes: [regime('nu réel', 460)],
    })
    expect(subjects()).toEqual([
      'Ce que vous avez changé',
      'À vérifier et à savoir',
      'Ce que dit l’annonce',
      'Les loyers',
      'L’impôt',
      'Tous les chiffres',
      'Les hypothèses du calcul',
    ])
  })

  it('leave out empty subjects', async () => {
    await details({ checks: [], said: [], lots: [], regimes: [] }, { warnings: [] })
    expect(subjects()).toEqual(['Le loyer', 'Tous les chiffres', 'Les hypothèses du calcul'])
  })

  it('say everything to check and to know, the ad’s first', async () => {
    await details({ checks: ['Travaux annoncés.'], warnings: ['Déficit foncier.'] })
    await subject('À vérifier et à savoir')
    expect(lines(screen.getByRole('list', { name: 'À vérifier et à savoir' }))).toEqual([
      'Travaux annoncés.',
      'Déficit foncier.',
      'Tranche d’imposition non donnée : 30 % retenue, à confirmer.',
    ])
  })

  it('prove what was read in the ad with its words', async () => {
    await details({
      said: [
        { what: '1 logement', quote: 'logement à l’étage' },
        { what: '1 local commercial', quote: 'Ancienne boulangerie' },
      ],
    })
    await subject('Ce que dit l’annonce')
    const list = screen.getByRole('list', { name: 'Passages de l’annonce' })
    expect(lines(list)).toEqual([
      '1 logement : logement à l’étage',
      '1 local commercial : Ancienne boulangerie',
    ])
    expect(within(list).getByText('Ancienne boulangerie').tagName).toBe('Q')
  })

  it('say the rent and what it is, its charges when there are some', async () => {
    await details({ rent_note: 'annonce : 460 € CC' })
    expect(texts((await subject('Le loyer')).children)).toEqual([
      '460 € par mois.',
      'annonce : 460 € CC',
    ])
  })

  it('say the charges taken out of the rent', async () => {
    await details({ monthly: { ...item('', 0).monthly, rent: 1280, rent_charges: 55 } })
    expect(texts((await subject('Le loyer')).children)).toEqual([
      '1 280 € par mois hors charges (55 € de charges en plus).',
    ])
  })

  it('list the lots with where each rent comes from, and the words of the ad', async () => {
    await details({
      lots: [
        { ...LOT, quote: 'Au RDC : T2 de 45 m² loué 300 € HC.' },
        { ...LOT, label: 'T3', rent_monthly: 585, charges_monthly: 40, source: 'estime' },
        { ...LOT, kind: 'garage', label: '3 garages', rent_monthly: 150, source: 'utilisateur' },
      ],
    })
    await subject('Les loyers')
    expect(lines(screen.getByRole('list', { name: 'Loyers par lot' }))).toEqual([
      'T2 (RDC)300 €lu dans l’annonce : Au RDC : T2 de 45 m² loué 300 € HC.',
      'T3585 €estimé, plus 40 € de charges',
      '3 garages150 €donné par vous',
    ])
  })

  it('say every other figure, the costs there are none of left out', async () => {
    await details()
    const held = await subject('Tous les chiffres')
    expect(rows(screen.getByRole('table', { name: 'Tous les chiffres' }))).toEqual([
      ['Prix', '44 500 €'],
      ['Prêt', '43 826 € sur 25 ans à 3,45 %'],
      ['Taxe foncière', '460 € par an'],
      ['Assurance du propriétaire', '150 € par an'],
      ['Entretien', '276 € par an'],
      ['Reste avant impôt', '+1 274 € par an'],
      ['Reste après impôt', '+720 € par an'],
      ['Rendement brut', '12,4 %'],
      ['Rendement net', '8,4 %'],
      ['Rendement après impôt', '5,0 %'],
    ])
    expect(within(held).queryByText(/Travaux/)).toBeNull()
  })

  it('name every owner cost', async () => {
    await details({
      owner_costs_detail: {
        property_tax: 1,
        co_ownership: 2,
        insurance: 3,
        maintenance: 4,
        management: 5,
      },
    })
    const table = screen.getByRole('table', { name: 'Tous les chiffres' })
    expect(rows(table).slice(2, 7)).toEqual([
      ['Taxe foncière', '1 € par an'],
      ['Copropriété', '2 € par an'],
      ['Assurance du propriétaire', '3 € par an'],
      ['Entretien', '4 € par an'],
      ['Gestion', '5 € par an'],
    ])
  })

  it.each([
    [
      { cost: 20000, financed: true, tax: 'deducted' as const },
      '20 000 €',
      'Travaux financés par le prêt, déduits des loyers la première année.',
    ],
    [
      { cost: 15000, financed: false, tax: 'depreciated' as const },
      '15 000 €',
      'Travaux payés comptant, amortis en LMNP au réel.',
    ],
    [
      { cost: 900, financed: true, tax: 'none' as const },
      '900 €',
      'Travaux financés par le prêt, sans effet sur l’impôt en micro.',
    ],
  ])('say the works, how they are paid and taxed: %o', async (works, cost, text) => {
    await details({ works })
    await subject('Tous les chiffres')
    const table = screen.getByRole('table', { name: 'Tous les chiffres' })
    expect(rows(table)[2]).toEqual(['Travaux à l’achat', cost])
    expect(screen.getByText(text)).toBeVisible()
  })

  it.each([
    [undefined, 'Première année, location nue, micro-foncier (abattement 30 %).'],
    ['Un an, au réel', 'Un an, au réel'],
  ])('list what the sums assumed, the card’s own title %s', async (subtitle, first) => {
    await details({}, { subtitle })
    await subject('Les hypothèses du calcul')
    expect(lines(screen.getByRole('list', { name: 'Hypothèses' }))).toEqual([
      first,
      'Taxe foncière 460 € par an (hypothèse par défaut).',
      'Vacance 1 mois par an.',
    ])
  })
})

const LOT: NonNullable<CashflowItem['lots']>[number] = {
  kind: 'logement',
  label: 'T2 (RDC)',
  rent_monthly: 300,
  charges_monthly: 0,
  source: 'annonce',
  quote: null,
}

const regime = (short: string, rent: number | undefined, extra = {}) => ({
  regime: short,
  short,
  label: `régime ${short}`,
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

describe('the tax regimes', () => {
  it('come best first, the one kept marked, those it cannot have named last', async () => {
    await details({
      regimes: [
        regime('nu micro', 460, { available: false, cashflow_after_tax: 900 }),
        regime('nu réel', 460, { chosen: true, cashflow_after_tax: -149 }),
        regime('LMNP réel', 522, { rent_adjusted: true, cashflow_after_tax: 29 }),
        regime('LMNP micro', undefined, { rent_adjusted: true, available: false }),
        regime('LMNP neuf', 460, { cashflow_after_tax: 40 }),
        regime('nu zone', 460, { cashflow_after_tax: 10 }),
      ],
    })
    const held = await subject('L’impôt')
    const list = screen.getByRole('list', { name: 'Reste par mois selon le régime' })
    expect(lines(list)).toEqual([
      'régime LMNP neuf+40 €',
      'régime LMNP réel, loyer 522 €+29 €',
      'régime nu zone+10 €',
      'régime nu réel (retenu)−149 €',
    ])
    const [first, , , kept] = within(list).getAllByRole('listitem')
    expect(kept).toHaveAttribute('aria-current', 'true')
    expect(first).not.toHaveAttribute('aria-current')
    expect(within(kept!).getByText('−149 €')).toHaveClass('text-danger-fg')
    expect(within(held).getByText('Impossible ici : nu micro, LMNP micro.')).toBeVisible()
  })

  it('say nothing of a rent moved but not known, nor of regimes all possible', async () => {
    await details({ regimes: [regime('nu réel', undefined, { rent_adjusted: true })] })
    expect(lines(screen.getByRole('list', { name: /selon le régime/ }))).toEqual([
      'régime nu réel+10 €',
    ])
    expect(screen.queryByText(/Impossible ici/)).toBeNull()
  })

  it('show no list when none is possible', async () => {
    await details({ regimes: [regime('nu réel', 460, { available: false })] })
    expect(screen.queryByRole('list', { name: /selon le régime/ })).toBeNull()
    expect(screen.getByText('Impossible ici : nu réel.')).toBeInTheDocument()
  })

  it('say the premium the rent was moved by, and its source', async () => {
    const regimes = [regime('nu réel', 460), regime('LMNP réel', 522, { rent_adjusted: true })]
    await details({ regimes, furnished: false, furnished_premium: PREMIUM })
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
    'never link a source that is not https: %s',
    async (source_url) => {
      const regimes = [regime('nu réel', 400, { rent_adjusted: true })]
      const premium = { ...PREMIUM, origin: 'local' as const, source_url, note: null }
      await details({ regimes, furnished: true, furnished_premium: premium })
      const line = screen.getByText(/ajusté pour les régimes de location nue/)
      expect(line).toHaveTextContent('mesurée dans la commune (source : Observatoire des loyers).')
      expect(within(line).queryByRole('link')).toBeNull()
    },
  )

  it('say a given premium without a source', async () => {
    const regimes = [regime('nu réel', 400, { rent_adjusted: true })]
    const premium = { ...PREMIUM, origin: 'given' as const, source_url: null, note: null }
    await details({ regimes, furnished: true, furnished_premium: premium })
    const line = screen.getByText(/ajusté pour les régimes/)
    expect(line).toHaveTextContent('13,5 %, donnée avec le calcul.')
    expect(line).not.toHaveTextContent('source')
  })

  it.each([
    [{ furnished: null, furnished_premium: null }, /^État du logement inconnu : même loyer/],
    [
      { furnished: true, furnished_premium: PREMIUM },
      /^Loyer d’un logement meublé, le même pour tous les régimes\.$/,
    ],
  ])('say the state the rent stands for: %o', async (extra, line) => {
    await details({ regimes: [regime('nu réel', 460)], ...extra })
    expect(screen.getByText(line)).toBeInTheDocument()
    expect(screen.queryByText(/Prime du meublé/)).toBeNull()
  })

  it('say nothing of the state on a card stored before it was asked', async () => {
    const card = await details({ regimes: [regime('nu réel', 460)] })
    expect(card).not.toHaveTextContent(/meublé|État du logement/)
  })
})

describe('several properties', () => {
  it('are one line each, the best first', () => {
    const card = draw({
      ...BLOCK,
      items: [item('A', -149), item('B', 12), item('C', 60), item('D', 12)],
    })
    expect(within(card).getByRole('heading', { level: 2 })).toHaveTextContent(
      'Ce qu’il vous reste chaque mois',
    )
    expect(lines(card)).toEqual(['C+60 €›', 'B+12 €›', 'D+12 €›', 'A−149 €›'])
    expect(within(article('A')).getByText('−149 €')).toHaveClass('text-danger-fg')
  })

  it('open on a click, one by one, with the way to the ad', async () => {
    draw(BLOCK)
    const first = article('F2 rue Danseuse')
    const line = within(first).getByRole('button')
    expect(line).toHaveAttribute('aria-expanded', 'false')
    await userEvent.click(line)
    expect(line).toHaveAttribute('aria-expanded', 'true')
    expect(document.getElementById(line.getAttribute('aria-controls')!)).toContainElement(
      within(first).getByText('Le bien se paie presque tout seul.'),
    )
    expect(within(first).getByRole('link', { name: 'Voir l’annonce' })).toHaveAttribute(
      'href',
      '/annonces/lbc%3A1',
    )
    const second = article('F2 Langevin')
    expect(within(second).queryByText(/Le bien se paie/)).toBeNull()
    await userEvent.click(within(second).getByRole('button'))
    expect(within(second).queryByRole('link')).toBeNull()
    await userEvent.click(within(first).getByRole('button', { name: /Détails/ }))
    expect(within(first).getByText('Vacance 1 mois par an.')).toBeInTheDocument()
    await userEvent.click(line)
    expect(within(first).queryByRole('link')).toBeNull()
  })

  it('stay open when the stored answer takes over from the one being written', async () => {
    const client = new QueryClient()
    const show = (b: CashflowBlock) => (
      <QueryClientProvider client={client}>
        <MemoryRouter>
          <CashflowBlockView block={b} chatId="c1" />
        </MemoryRouter>
      </QueryClientProvider>
    )
    const { rerender } = render(show(BLOCK))
    await userEvent.click(within(article('F2 Langevin')).getByRole('button'))
    const details = () => screen.getByRole('button', { name: /étails de F2 Langevin$/ })
    await userEvent.click(details())
    expect(screen.queryByRole('button', { name: /^Modifier/ })).toBeNull()

    const inputs = { price: 44500 } as CashflowItem['inputs']
    const items = BLOCK.items.map((i) => ({ ...i, inputs }))
    const place = { message: 2, index: 0 }
    // Computed again as a whole: one property without its figures, and none can change.
    rerender(show({ ...BLOCK, items: [items[0]!, BLOCK.items[1]!], place }))
    expect(details()).toHaveAttribute('aria-expanded', 'true')
    expect(screen.queryByRole('button', { name: /^Modifier/ })).toBeNull()
    rerender(show({ ...BLOCK, items, place }))
    expect(details()).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByRole('button', { name: /^Modifier/ })).toBeVisible()
  })

  it('keep their places when a figure changes', () => {
    const block = { ...BLOCK, items: [item('A', 60), item('B', 12)] }
    const show = (b: CashflowBlock) => (
      <MemoryRouter>
        <CashflowBlockView block={b} />
      </MemoryRouter>
    )
    const { rerender } = render(show(block))
    rerender(show({ ...block, items: [item('A', -90), item('B', 12)] }))
    expect(lines(screen.getByRole('group'))).toEqual(['A−90 €›', 'B+12 €›'])
  })
})

describe('in an answer', () => {
  it.each([
    ['is drawn', BLOCK, 1],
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
    expect(screen.queryAllByRole('group', { name: 'Cash-flow des F2' })).toHaveLength(cards)
  })
})
