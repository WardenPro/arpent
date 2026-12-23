import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import type { ListingBudget, ListingFull, PurchaseBudget } from '../../api/client'
import { makeCard, renderPage, sent, stubApi } from '../../test/utils'
import { BudgetBlock } from './BudgetBlock'

const BUDGET = '/api/v1/listings/a1/budget'

function purchase(extra: Partial<PurchaseBudget> = {}): ListingBudget {
  return {
    listing_id: 'a1',
    kind: 'purchase',
    rent: null,
    purchase: {
      price: 250000,
      down_payment: 25000,
      down_payment_assumed: true,
      loan_amount: 246212,
      monthly_payment: 1288,
      monthly_credit: 1226,
      monthly_insurance: 62,
      interest_total: 121652,
      insurance_total: 18466,
      credit_cost: 140118,
      notary_fees: 18750,
      guarantee_fees: 2462,
      income_required: 3679,
      years: 25,
      rate_pct: 3.45,
      rate_indicative: true,
      insurance_pct: 0.3,
      notary_pct: 7.5,
      guarantee_pct: 1,
      debt_ratio_pct: 35,
      new_build: false,
      warnings: [],
      ...extra,
    },
  }
}

function rent(id = 'a1', amount = 850): ListingBudget {
  return {
    listing_id: id,
    kind: 'rent',
    purchase: null,
    rent: { rent: amount, income_multiple: 3, income_required: amount * 3 },
  }
}

const sale = (extra: Partial<ListingFull> = {}) => makeCard('a1', extra) as ListingFull

function block(listing: ListingFull = sale()) {
  return renderPage(<BudgetBlock listing={listing} />)
}

/** The answer, once it is there: the live region that reads it out. */
async function ready(label = 'Mensualité estimée'): Promise<HTMLElement> {
  const answer = (await screen.findByText(label)).parentElement!
  expect(answer).toHaveAttribute('role', 'status')
  return answer
}

/** The budget requests sent, in order. */
const asked = (spy: ReturnType<typeof stubApi>) => sent(spy).filter((r) => r.includes('/budget'))

describe('BudgetBlock', () => {
  it.each([
    ['a car', { kind: 'car' as const }],
    ['an ad without a price', { price: null }],
    ['an ad priced at zero', { price: 0 }],
    ['an ad with a negative price', { price: -1 }],
  ])('shows nothing, and asks nothing, for %s', (_name, extra) => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    const { container } = block(sale(extra))
    expect(container).toBeEmptyDOMElement()
    expect(asked(spy)).toEqual([])
  })

  it('shows its own skeleton, and the settings, while the figures load', () => {
    stubApi({ [BUDGET]: () => new Promise<never>(() => {}) })
    block()
    expect(screen.getByRole('status', { name: 'Chargement du budget' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.getByRole('region', { name: 'Budget' })).toBeInTheDocument()
    // No duration is claimed before the server has said its default.
    expect(screen.getByLabelText('Durée')).toHaveDisplayValue('…')
    expect(screen.queryByText('Budget indisponible pour le moment.')).not.toBeInTheDocument()
    expect(screen.queryByRole('list', { name: 'Hypothèses du calcul' })).not.toBeInTheDocument()
  })

  it('says it is unavailable, quietly, and keeps the settings at hand', async () => {
    stubApi({ [BUDGET]: () => ({ status: 503, body: { detail: 'x' } }) })
    block()
    expect(await screen.findByText('Budget indisponible pour le moment.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    expect(screen.getByRole('form', { name: 'Réglages du prêt' })).toBeInTheDocument()
  })

  it('gives the payment of a sale, its costs and every assumption', async () => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()

    const answer = await ready()
    expect(answer).toHaveAttribute('aria-live', 'polite')
    expect(answer).toHaveAttribute('aria-atomic', 'true')
    expect(answer).toHaveTextContent(
      /^Mensualité estimée1\s288 €\/moissur 25 ans à 3,45 %, dont 62 € d’assurance$/,
    )
    // Nothing sent but the ad: the defaults are the server's.
    expect(asked(spy)).toEqual([`GET ${BUDGET}`])

    const region = screen.getByRole('region', { name: 'Budget' })
    const stat = (label: string) => within(region).getByText(label).nextElementSibling
    expect(stat('Montant emprunté')).toHaveTextContent(/^246\s212 €$/)
    // A figure without a note carries no empty line under it.
    expect(stat('Montant emprunté')?.children).toHaveLength(0)
    expect(stat('Frais de notaire')?.children).toHaveLength(1)
    expect(stat('Frais de notaire')).toHaveTextContent(/^≈ 18\s750 €ancien, 7,5 %$/)
    expect(stat('Coût du crédit')).toHaveTextContent(/^140\s118 €intérêts et assurance$/)
    expect(stat('Revenu net nécessaire')).toHaveTextContent(
      /^3\s679 €\/mois35 % d’endettement au plus$/,
    )

    const notes = within(screen.getByRole('list', { name: 'Hypothèses du calcul' }))
      .getAllByRole('listitem')
      .map((li) => li.textContent?.replace(/\s/g, ' '))
    expect(notes).toEqual([
      'Apport de 25 000 € (par défaut, 10 % du prix).',
      'Prêt sur 25 ans à 3,45 % (taux indicatif, à remplacer par celui d’une banque ou d’un courtier), assurance 0,3 % par an du capital emprunté.',
      'Frais de notaire 7,5 % du prix (ancien) et garantie 1 % du prêt, ajoutés au montant à financer.',
      'Revenu nécessaire : une mensualité d’au plus 35 % du revenu net avant impôt, assurance comprise (règle HCSF).',
      'Estimation, pas une offre de prêt.',
    ])
    expect(screen.queryByRole('list', { name: 'À savoir sur ce prêt' })).not.toBeInTheDocument()
  })

  it('shows the server’s defaults in the fields without claiming them as typed', async () => {
    stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    const apport = screen.getByLabelText('Apport (€)')
    expect(apport).toHaveValue(null)
    expect(apport.getAttribute('placeholder')).toMatch(/^25\s000$/)
    expect(apport).toHaveAttribute('aria-invalid', 'false')
    expect(apport).not.toHaveAttribute('aria-describedby')
    const rate = screen.getByLabelText('Taux (% par an)')
    expect(rate).toHaveValue(null)
    expect(rate).toHaveAttribute('placeholder', '3,45 (indicatif)')
    expect(rate).toHaveAttribute('aria-invalid', 'false')
    expect(rate).not.toHaveAttribute('aria-describedby')
    const years = screen.getByLabelText('Durée')
    expect(years).toHaveValue('25')
    expect(within(years).getAllByRole('option')).toHaveLength(4)
    expect(years).toHaveDisplayValue('25 ans')
    expect(screen.getByLabelText('Logement neuf (frais de notaire réduits)')).not.toBeChecked()
    expect(localStorage.getItem('arpent.budget')).toBeNull()
    // The three fields look alike, and like the filters' own.
    const look = 'mt-1 w-full rounded-md border border-line bg-bg px-2.5 py-1.5 text-sm'
    expect(apport).toHaveProperty('className', look)
    expect(rate).toHaveProperty('className', look)
    expect(years).toHaveProperty('className', `dropdown ${look}`)
  })

  it('words a new build, the reader’s own figures and the warnings', async () => {
    stubApi({
      [BUDGET]: () => ({
        body: purchase({
          new_build: true,
          notary_pct: 2.5,
          down_payment_assumed: false,
          rate_indicative: false,
          warnings: ['Apport trop court.', 'Durée hors norme.'],
        }),
      }),
    })
    block()
    await ready()
    expect(screen.getByText('Frais de notaire').nextElementSibling).toHaveTextContent(
      /neuf, 2,5 %$/,
    )
    const notes = within(screen.getByRole('list', { name: 'Hypothèses du calcul' }))
      .getAllByRole('listitem')
      .map((li) => li.textContent?.replace(/\s/g, ' '))
    expect(notes.slice(0, 3)).toEqual([
      'Apport de 25 000 €.',
      'Prêt sur 25 ans à 3,45 %, assurance 0,3 % par an du capital emprunté.',
      'Frais de notaire 2,5 % du prix (neuf) et garantie 1 % du prêt, ajoutés au montant à financer.',
    ])
    expect(
      within(screen.getByRole('list', { name: 'À savoir sur ce prêt' }))
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual(['Apport trop court.', 'Durée hors norme.'])
    expect(screen.getByLabelText('Apport (€)')).not.toHaveAttribute('placeholder')
    expect(screen.getByLabelText('Taux (% par an)')).not.toHaveAttribute('placeholder')
  })

  it('recomputes once the reader has set the down payment, and keeps it', async () => {
    const spy = stubApi({
      [BUDGET]: (url) => ({
        body: purchase(
          url.searchParams.has('down_payment')
            ? { monthly_payment: 1205, down_payment: 40000, down_payment_assumed: false }
            : {},
        ),
      }),
    })
    block()
    await ready()
    await userEvent.type(screen.getByLabelText('Apport (€)'), '40000')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent(/1\s205 €\/mois/))
    // One request for the whole figure, not one per keystroke.
    expect(asked(spy)).toEqual([`GET ${BUDGET}`, `GET ${BUDGET}?down_payment=40000`])
    expect(JSON.parse(localStorage.getItem('arpent.budget')!)).toEqual({
      downPayment: 40000,
      years: null,
      ratePct: null,
    })
    // The figures stayed on screen meanwhile: no skeleton came back.
    expect(screen.queryByRole('status', { name: 'Chargement du budget' })).not.toBeInTheDocument()
  })

  it('keeps the figures on screen while new settings load', async () => {
    const spy = stubApi({
      [BUDGET]: (url) => (url.search ? new Promise<never>(() => {}) : { body: purchase() }),
    })
    block()
    await ready()
    await userEvent.type(screen.getByLabelText('Apport (€)'), '40000')
    await waitFor(() => expect(asked(spy)).toHaveLength(2))
    expect(screen.getByRole('status')).toHaveTextContent(/1\s288 €\/mois/)
    expect(screen.getByRole('status')).not.toHaveAttribute('aria-busy')
    expect(screen.getByRole('list', { name: 'Hypothèses du calcul' })).toBeInTheDocument()
  })

  it('keeps the budget under its ad in the cache, as the rest of what is known of it', async () => {
    stubApi({ [BUDGET]: () => ({ body: rent() }) })
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={client}>
        <BudgetBlock listing={sale({ kind: 'for_rent', price: 850 })} />
      </QueryClientProvider>,
    )
    await ready('Revenu net nécessaire')
    expect(client.getQueriesData({ queryKey: ['listing', 'a1', 'budget'] })).toEqual([
      [['listing', 'a1', 'budget', undefined, false], rent()],
    ])
  })

  it('sends the duration, the rate and the new build with the request', async () => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    await userEvent.selectOptions(screen.getByLabelText('Durée'), '20 ans')
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?years=20`))
    await userEvent.type(screen.getByLabelText('Taux (% par an)'), '3.1')
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?years=20&rate_pct=3.1`))
    await userEvent.click(screen.getByLabelText('Logement neuf (frais de notaire réduits)'))
    await waitFor(() =>
      expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?years=20&rate_pct=3.1&new_build=true`),
    )
    expect(screen.getByLabelText('Logement neuf (frais de notaire réduits)')).toBeChecked()
    expect(JSON.parse(localStorage.getItem('arpent.budget')!)).toEqual({
      downPayment: null,
      years: 20,
      ratePct: 3.1,
    })
    // Emptied, a field goes back to the server's default.
    await userEvent.clear(screen.getByLabelText('Taux (% par an)'))
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?years=20&new_build=true`))
    await userEvent.click(screen.getByLabelText('Logement neuf (frais de notaire réduits)'))
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?years=20`))
  })

  it('starts from the settings kept in the browser, zero included', async () => {
    localStorage.setItem('arpent.budget', '{"downPayment":0,"years":15,"ratePct":0}')
    const spy = stubApi({
      [BUDGET]: () => ({ body: purchase({ years: 25, down_payment_assumed: false }) }),
    })
    block()
    await ready()
    expect(asked(spy)).toEqual([`GET ${BUDGET}?down_payment=0&years=15&rate_pct=0`])
    expect(screen.getByLabelText('Apport (€)')).toHaveValue(0)
    expect(screen.getByLabelText('Taux (% par an)')).toHaveValue(0)
    // The reader's duration, not the one the answer happens to carry.
    expect(screen.getByLabelText('Durée')).toHaveValue('15')
  })

  it.each([
    ['Taux (% par an)', '20', 'Taux : entre 0 et 15 % par an.'],
    ['Taux (% par an)', '-1', 'Taux : entre 0 et 15 % par an.'],
    ['Apport (€)', '-5', 'Apport : un montant positif, en euros.'],
    ['Apport (€)', '2000000000', 'Apport : un montant positif, en euros.'],
  ])('refuses %s = %s: says why, asks nothing, keeps nothing', async (label, typed, why) => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    const field = screen.getByLabelText(label)
    await userEvent.type(field, typed)
    const message = screen.getByText(why)
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAttribute('aria-describedby', message.id)
    expect(message.id).not.toBe('')
    // Only the faulty field is marked.
    expect(
      screen.getAllByRole('spinbutton').filter((f) => f.getAttribute('aria-invalid') === 'true'),
    ).toEqual([field])
    expect(screen.getAllByText(/^(Taux|Apport) : /)).toEqual([message])
    await new Promise((done) => setTimeout(done, 400))
    // What was in range on the way (« 2 », « 20 000 »…) may have been asked; the refused value never.
    expect(asked(spy).some((r) => r.endsWith(`=${typed}`))).toBe(false)
    expect(localStorage.getItem('arpent.budget') ?? '').not.toContain(typed)
    // The figures of the last valid settings stay.
    expect(screen.getByRole('status')).toHaveTextContent('Mensualité estimée')
  })

  it('goes on answering the other fields while one is refused', async () => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    await userEvent.type(screen.getByLabelText('Apport (€)'), '-5')
    await userEvent.type(screen.getByLabelText('Taux (% par an)'), '3')
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?rate_pct=3`))
    expect(screen.getByText('Apport : un montant positif, en euros.')).toBeInTheDocument()
    // Fixed, the field counts again, beside the rate set meanwhile.
    await userEvent.clear(screen.getByLabelText('Apport (€)'))
    await userEvent.type(screen.getByLabelText('Apport (€)'), '9')
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?down_payment=9&rate_pct=3`))
    expect(screen.queryByText('Apport : un montant positif, en euros.')).not.toBeInTheDocument()
    // A refused rate keeps the last one in range, and the down payment still follows.
    await userEvent.type(screen.getByLabelText('Taux (% par an)'), '0')
    await userEvent.type(screen.getByLabelText('Apport (€)'), '1')
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?down_payment=91&rate_pct=3`))
    expect(JSON.parse(localStorage.getItem('arpent.budget')!)).toEqual({
      downPayment: 91,
      years: null,
      ratePct: 3,
    })
  })

  it('accepts the limits themselves', async () => {
    const spy = stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    await userEvent.type(screen.getByLabelText('Taux (% par an)'), '15')
    await userEvent.type(screen.getByLabelText('Apport (€)'), '1000000000')
    await waitFor(() =>
      expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?down_payment=1000000000&rate_pct=15`),
    )
    expect(screen.queryByText(/^(Taux|Apport) : /)).not.toBeInTheDocument()
  })

  it('does not reload the page when Enter is pressed in a field', async () => {
    stubApi({ [BUDGET]: () => ({ body: purchase() }) })
    block()
    await ready()
    const form = screen.getByRole('form', { name: 'Réglages du prêt' })
    const submit = new Event('submit', { bubbles: true, cancelable: true })
    form.dispatchEvent(submit)
    expect(submit.defaultPrevented).toBe(true)
  })

  it('gives the income a rent asks for, with the rule behind it', async () => {
    const spy = stubApi({ [BUDGET]: () => ({ body: rent() }) })
    block(sale({ kind: 'for_rent', price: 850 }))
    const answer = await ready('Revenu net nécessaire')
    expect(answer).toHaveAttribute('aria-live', 'polite')
    expect(answer).toHaveAttribute('aria-atomic', 'true')
    expect(answer).toHaveTextContent(
      /^Revenu net nécessaire2\s550 €\/mois3 fois le loyer de 850 €$/,
    )
    expect(asked(spy)).toEqual([`GET ${BUDGET}`])
    expect(screen.queryByRole('form')).not.toBeInTheDocument()
    expect(
      within(screen.getByRole('list', { name: 'Hypothèses du calcul' }))
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual([
      'Règle usuelle des bailleurs et des assurances loyers impayés : des revenus nets, avant impôt, d’au moins 3 fois le loyer charges comprises.',
      'Si le loyer affiché ne comprend pas les charges, comptez-les en plus.',
      'Avec un garant (ou la garantie Visale), un bailleur peut accepter davantage.',
      'Estimation : chaque bailleur fixe ses propres critères.',
    ])
  })

  it('ignores the stored loan settings for a rental', async () => {
    localStorage.setItem('arpent.budget', '{"downPayment":5000,"years":15,"ratePct":3}')
    const spy = stubApi({ [BUDGET]: () => ({ body: rent() }) })
    block(sale({ kind: 'for_rent', price: 850 }))
    await ready('Revenu net nécessaire')
    expect(asked(spy)).toEqual([`GET ${BUDGET}`])
  })

  it('shows a rental’s skeleton, then says when it is unavailable', async () => {
    let fail: () => void = () => {}
    stubApi({
      [BUDGET]: () =>
        new Promise((resolve) => {
          fail = () => resolve({ status: 503, body: { detail: 'x' } })
        }),
    })
    block(sale({ kind: 'for_rent', price: 850 }))
    expect(await screen.findByRole('status', { name: 'Chargement du budget' })).toBeInTheDocument()
    expect(screen.queryByText('Budget indisponible pour le moment.')).not.toBeInTheDocument()
    fail()
    expect(await screen.findByText('Budget indisponible pour le moment.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('never shows one ad’s figures under another ad', async () => {
    stubApi({
      [BUDGET]: () => ({ body: rent('a1', 850) }),
      '/api/v1/listings/b2/budget': () => new Promise<never>(() => {}),
    })
    function Two() {
      const [id, setId] = useState('a1')
      return (
        <>
          <button onClick={() => setId('b2')}>autre</button>
          <BudgetBlock listing={{ ...sale({ kind: 'for_rent', price: 850 }), id }} />
        </>
      )
    }
    renderPage(<Two />)
    expect(await screen.findByText(/2\s550 €\/mois/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'autre' }))
    expect(screen.queryByText(/2\s550 €\/mois/)).not.toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Chargement du budget' })).toBeInTheDocument()
  })

  it('starts each sale as an old build, whatever the last one was', async () => {
    const spy = stubApi({
      [BUDGET]: () => ({ body: purchase() }),
      '/api/v1/listings/b2/budget': () => ({ body: { ...purchase(), listing_id: 'b2' } }),
    })
    function Two() {
      const [id, setId] = useState('a1')
      return (
        <>
          <button onClick={() => setId('b2')}>autre</button>
          <BudgetBlock listing={{ ...sale(), id }} />
        </>
      )
    }
    renderPage(<Two />)
    await ready()
    await userEvent.click(screen.getByLabelText('Logement neuf (frais de notaire réduits)'))
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${BUDGET}?new_build=true`))
    await userEvent.click(screen.getByRole('button', { name: 'autre' }))
    await waitFor(() => expect(asked(spy).at(-1)).toBe('GET /api/v1/listings/b2/budget'))
    expect(screen.getByLabelText('Logement neuf (frais de notaire réduits)')).not.toBeChecked()
  })
})
