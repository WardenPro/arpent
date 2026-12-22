import { configure, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Link } from 'react-router'
import { beforeEach, describe, expect, it } from 'vitest'
import type { Favorite, ListingBudget, ListingDetail, ListingFull } from '../../api/client'
import { writeBudget } from '../../lib/budget'
import {
  holdReplies,
  makeCard,
  makeEnvirons,
  makeFavorite,
  renderPage,
  sent,
  stubApi,
} from '../../test/utils'
import { ComparePage } from './ComparePage'

// The page waits for several answers and is long to query: a second is short on a busy machine.
configure({ asyncUtilTimeout: 3000 })

type Handlers = Parameters<typeof stubApi>[0]

const DAY = 86_400
const SEEN = 1_797_000_000

function detail(id: string, extra: Partial<ListingFull> = {}, more: Partial<ListingDetail> = {}) {
  const listing = { ...makeCard(id, extra), days_online: 12, ...extra } as ListingFull
  return { listing, cells: [], sales: [], price_history: [], ...more } as unknown as ListingDetail
}

function loan(id: string, monthly_payment: number): ListingBudget {
  return {
    listing_id: id,
    kind: 'purchase',
    rent: null,
    purchase: {
      price: 250000,
      down_payment: 25000,
      down_payment_assumed: true,
      loan_amount: 246212,
      monthly_payment,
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
    },
  }
}

/** Two sales, each with its page, its budget and its surroundings. */
const TWO: Handlers = {
  '/api/v1/listings/a1': () => ({
    body: detail(
      'a1',
      {
        price: 240_000,
        price_per_sqm: 3536.4,
        dpe: 'D',
        market: { decote_pct: 12.4 } as ListingFull['market'],
        proximity: { station_m: 900, ecole_m: null } as unknown as ListingFull['proximity'],
      },
      {
        price_history: [
          { price: 250_000, observed_at: SEEN - 30 * DAY },
          { price: 240_000, observed_at: SEEN },
        ] as ListingDetail['price_history'],
      },
    ),
  }),
  '/api/v1/listings/a2': () => ({
    body: detail(
      'a2',
      { price: 300_000, price_per_sqm: 3535.8, dpe: null, surface: null },
      { price_history: [{ price: 300_000, observed_at: SEEN }] as ListingDetail['price_history'] },
    ),
  }),
  '/api/v1/listings/a1/budget': () => ({ body: loan('a1', 1236) }),
  '/api/v1/listings/a2/budget': () => ({ body: loan('a2', 1545) }),
  '/api/v1/listings/a1/environs': () => ({ body: makeEnvirons('a1') }),
  '/api/v1/listings/a2/environs': () => ({ body: makeEnvirons('a2', { risks: [] }) }),
}

const SALES = [
  makeFavorite('a1', { stage: 'offer', note: 'Bien exposé', offer_amount: 230_000 }),
  makeFavorite('a2'),
]

function show(favorites: Favorite[], biens: string, routes: Handlers = TWO) {
  const spy = stubApi({ 'GET /api/v1/me/favorites': () => ({ body: favorites }), ...routes })
  return {
    spy,
    ...renderPage(<ComparePage />, {
      path: `/favoris/comparer?biens=${biens}`,
      route: '/favoris/comparer',
    }),
  }
}

/** The cells of a line, in the order of the ads. */
async function row(label: RegExp) {
  const line = (await screen.findByRole('rowheader', { name: label })).closest('tr')!
  return within(line).getAllByRole('cell')
}

/** What a line says, once its answers are in. */
const says = (label: RegExp, ...cells: (string | RegExp)[]) =>
  waitFor(async () => {
    const found = await row(label)
    expect(found).toHaveLength(cells.length)
    cells.forEach((text, i) => expect(found[i]).toHaveTextContent(text))
  })

const DOWN = () => ({ status: 503, body: { detail: 'indisponible' } })

describe('ComparePage', () => {
  beforeEach(() => localStorage.clear())

  it('sets two sales side by side, and says what is missing', async () => {
    show(SALES, 'a1,a2')
    await says(/^Prix$/, /^240\s000\s€\s?Le plus bas$/, /^300\s000\s€$/)
    // 3 536,4 and 3 535,8 read the same: neither is called the lowest.
    await says(/^Prix au m²/, /^3\s536\s€\/m²$/, /^3\s536\s€\/m²$/)
    await says(/^Écart au marché/, /^12 % sous le marché$/, /^Non calculé$/)
    await says(/^Mensualité/, /^1\s236\s€\/mois\s?La plus basse$/, /^1\s545\s€\/mois$/)
    await says(/^Surface$/, /^63 m²$/, /^Non renseigné$/)
    await says(/^Pièces$/, /^3$/, /^3$/)
    await says(/^DPE$/, /D$/, /^Non renseigné$/)
    await says(/^En ligne$/, /^12 jours$/, /^12 jours$/)
    await says(/^Évolution du prix$/, /^−4 %\s?1 baisse depuis le/, /^Inchangé depuis le/)
    // The stored distance first, else the nearest place found around.
    await says(/^Gare/, /^900 m\s?La plus proche$/, /^2,4 km$/)
    await says(/^École/, /^380 m$/, /^380 m$/)
    await says(
      /^Risques à regarder/,
      /argiles\s?Exposition forte.*catastrophe naturelle.*1 risque non renseigné$/,
      /^Non renseigné$/,
    )
    await says(/^Votre offre$/, /^230\s000\s€$/, /^Aucune$/)
    await says(/^Votre note$/, /^Bien exposé$/, /^Aucune$/)
    await says(/^Visite$/, /^Pas de date$/, /^Pas de date$/)
    expect(
      screen.getByText(/prêt sur 25 ans à 3,45 % \(taux indicatif\), apport de 10 %/),
    ).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
    // Two is the fewest one compares: none can be taken out.
    expect(screen.queryByRole('link', { name: /^Ne plus comparer/ })).not.toBeInTheDocument()
    // Every ad asked for is there: nothing to say of the others.
    expect(screen.queryByText(/de côté/)).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Appartement, 3 pièces, 63 m²' })).toHaveAttribute(
      'href',
      '/annonces/a1',
    )
    expect(screen.getByText(/Un prix loin sous le marché/)).toBeInTheDocument()
    expect(screen.getByText(/se changent dans le bloc « Budget »/)).toBeInTheDocument()
  })

  it('says under its label what a line rests on, and keeps the labels in sight', async () => {
    show(SALES, 'a1,a2')
    await row(/^Prix$/)
    for (const basis of [
      'ventes DVF autour',
      'crédit et assurance',
      'à vol d’oiseau',
      'maternelle ou élémentaire',
      'Géorisques',
    ])
      expect(screen.getByText(basis)).toBeInTheDocument()
    // The ads scroll sideways under them.
    for (const label of screen.getAllByRole('rowheader')) expect(label).toHaveClass('sticky')
  })

  it('computes the payments with the reader’s own settings', async () => {
    writeBudget({ downPayment: 40_000, years: 15, ratePct: 3.1 })
    const own = loan('a1', 1500)
    Object.assign(own.purchase!, {
      down_payment: 40_000,
      down_payment_assumed: false,
      years: 15,
      rate_pct: 3.1,
      rate_indicative: false,
    })
    const { spy } = show(SALES, 'a1,a2', {
      ...TWO,
      '/api/v1/listings/a1/budget': () => ({ body: own }),
    })
    expect(
      await screen.findByText(/prêt sur 15 ans à 3,1 %, apport de 40\s000 €, frais de notaire/),
    ).toBeInTheDocument()
    expect(sent(spy)).toContain(
      'GET /api/v1/listings/a1/budget?down_payment=40000&years=15&rate_pct=3.1',
    )
  })

  it('marks the furthest under the market as the lowest, not as the best', async () => {
    const at = (id: string, decote_pct: number) => () => ({
      body: detail(id, { market: { decote_pct } as ListingFull['market'] }),
    })
    show(SALES, 'a1,a2', {
      ...TWO,
      '/api/v1/listings/a1': at('a1', 33),
      '/api/v1/listings/a2': at('a2', -6),
    })
    await says(
      /^Écart au marché/,
      /^33 % sous le marché\s?Le plus bas$/,
      /^6 % au-dessus du marché$/,
    )
    expect(screen.getByText(/un repère et non un conseil/)).toBeInTheDocument()
  })

  it('changes a stage from the table', async () => {
    const { spy } = show(SALES, 'a1,a2', {
      ...TWO,
      'PATCH /api/v1/me/favorites/a2': async (_u, req) => ({
        body: { ...SALES[1], ...((await req.json()) as object) },
      }),
    })
    const stage = within((await row(/^Étape$/))[1]!).getByRole('combobox')
    await userEvent.selectOptions(stage, 'Visite')
    await waitFor(() => expect(stage).toHaveDisplayValue('Visite'))
    expect(spy.mock.calls.filter(([r]) => (r as Request).method === 'PATCH')).toHaveLength(1)
  })

  it('compares rentals on their rent, with no loan and no offer', async () => {
    const rental = (id: string, price: number, median: number | null) =>
      detail(
        id,
        { kind: 'for_rent', price, price_per_sqm: id === 'r1' ? 18 : 18.02 },
        {
          rents: { summaries: [{ median: null }, { median }] } as unknown as ListingDetail['rents'],
        },
      )
    show(
      [makeFavorite('r1', { kind: 'for_rent' }), makeFavorite('r2', { kind: 'for_rent' })],
      'r1,r2',
      {
        '/api/v1/listings/r1': () => ({ body: rental('r1', 900, 1000) }),
        '/api/v1/listings/r2': () => ({ body: rental('r2', 1000, null) }),
        '/api/v1/listings/r1/budget': () => ({
          body: {
            listing_id: 'r1',
            kind: 'rent',
            purchase: null,
            rent: { rent: 900, income_multiple: 3, income_required: 2700 },
          },
        }),
      },
    )
    await says(/^Loyer$/, /^900\s€\s\/mois\s?Le plus bas$/, /^1\s000\s€\s\/mois$/)
    // Two cents apart, and shown to the cent: only one is the lowest.
    await says(/^Loyer au m²/, /^18\s€\/m²\/mois\s?Le plus bas$/, /^18,02\s€\/m²\/mois$/)
    await says(/^Écart au marché/, /^10 % sous le marché$/, /^Trop peu d’annonces$/)
    await says(/^Revenu net nécessaire$/, /^2\s700\s€\/mois$/, /^Non calculé$/)
    expect(screen.queryByRole('rowheader', { name: /^Mensualité/ })).not.toBeInTheDocument()
    expect(screen.queryByRole('rowheader', { name: 'Votre offre' })).not.toBeInTheDocument()
    expect(screen.queryByText(/prêt sur/)).not.toBeInTheDocument()
    expect(screen.getByText(/3 fois le loyer/)).toBeInTheDocument()
    expect(screen.getByRole('rowheader', { name: 'Évolution du loyer' })).toBeInTheDocument()
    expect(screen.getByRole('rowheader', { name: 'Visite' })).toBeInTheDocument()
    expect(screen.getByRole('rowheader', { name: 'Votre note' })).toBeInTheDocument()
    expect(screen.getByText('loyers demandés autour')).toBeInTheDocument()
    expect(screen.getByText(/Un loyer loin sous le marché/)).toBeInTheDocument()
  })

  it('compares an ad that is not a favourite too, with nothing of the reader’s on it', async () => {
    const { spy } = show([SALES[0]!], 'a1,a2', {
      ...TWO,
      '/api/v1/listings/cards': (url) => ({
        body: url.searchParams.getAll('ids').map((id) => makeCard(id)),
      }),
    })
    await says(/^Votre note$/, /^Bien exposé$/, /^Pas dans vos favoris$/)
    await says(/^Étape$/, /Offre/, /^Pas dans vos favoris$/)
    await says(/^Votre offre$/, /^230\s000\s€$/, /^Pas dans vos favoris$/)
    expect(screen.queryByText(/de côté/)).not.toBeInTheDocument()
    // Only the favourites can be ticked again on their page.
    expect(screen.getByRole('link', { name: 'Favoris' })).toHaveAttribute(
      'href',
      '/favoris?choix=a1',
    )
    // The cards are asked for the ads that are not kept, and for them alone.
    const asked = spy.mock.calls.map(([req]) => new URL((req as Request).url))
    const cards = asked.filter((u) => u.pathname.endsWith('/cards'))
    expect(cards.map((u) => u.search)).toEqual(['?ids=a2'])
  })

  it('goes back to the conversation it was opened from', async () => {
    stubApi({ 'GET /api/v1/me/favorites': () => ({ body: SALES }), ...TWO })
    renderPage(<ComparePage />, {
      path: { pathname: '/favoris/comparer', search: '?biens=a1,a2', state: { chat: 'c1' } },
      route: '/favoris/comparer',
    })
    expect(await screen.findByRole('table')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Retour à la conversation' })).toHaveAttribute(
      'href',
      '/chat/c1',
    )
  })

  it('says when the ads do not load', async () => {
    show(SALES, 'a1,x', { ...TWO, '/api/v1/listings/cards': () => ({ status: 503, body: {} }) })
    expect(await screen.findByRole('alert')).toHaveTextContent('Les biens ne se chargent pas.')
  })

  it('leaves out what the site does not know or is not of the same kind, and says so', async () => {
    const more = ['a3', 'a4', 'a5'].map((id) => makeFavorite(id))
    show([...SALES, ...more, makeFavorite('r1', { kind: 'for_rent' })], 'a1,autre,r1,a2,a3,a4,a5', {
      ...TWO,
      '/api/v1/listings/cards': () => ({ body: [] }),
    })
    expect(await screen.findByText(/^3 biens laissés de côté/)).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader')).toHaveLength(4)
    expect(screen.getByRole('link', { name: 'Favoris' })).toHaveAttribute(
      'href',
      '/favoris?choix=a1,a2,a3,a4',
    )
  })

  it('counts an ad that is neither a favourite nor on the site, alone too', async () => {
    show(SALES, 'autre', { ...TWO, '/api/v1/listings/cards': () => ({ body: [] }) })
    expect(await screen.findByText(/^1 bien laissé de côté/)).toBeInTheDocument()
    expect(screen.getByText(/Choisissez au moins deux biens/)).toBeInTheDocument()
    // None is chosen: the way back names none.
    expect(screen.getByRole('link', { name: 'Favoris' })).toHaveAttribute('href', '/favoris')
  })

  it('takes an ad out of three, in the address too', async () => {
    const { location } = show([...SALES, makeFavorite('a3')], 'a1,a3,a2')
    await userEvent.click(
      await screen.findByRole('link', { name: 'Ne plus comparer : Appartement a3' }),
    )
    expect(location.current).toBe('/favoris/comparer?biens=a1,a2')
    expect(screen.getAllByRole('columnheader')).toHaveLength(2)
  })

  it('reads the reader’s settings again for another set of ads', async () => {
    const spy = stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [...SALES, makeFavorite('a3')] }),
      ...TWO,
    })
    renderPage(
      <>
        <Link to="/favoris/comparer?biens=a1,a3">Autres biens</Link>
        <ComparePage />
      </>,
      { path: '/favoris/comparer?biens=a1,a2', route: '/favoris/comparer' },
    )
    await screen.findByRole('table')
    writeBudget({ downPayment: 40_000, years: 15, ratePct: 3.1 })
    await userEvent.click(screen.getByRole('link', { name: 'Autres biens' }))
    await waitFor(() =>
      expect(sent(spy)).toContain(
        'GET /api/v1/listings/a3/budget?down_payment=40000&years=15&rate_pct=3.1',
      ),
    )
  })

  it('asks for a second ad when one is left', async () => {
    show(SALES, 'a1')
    expect(await screen.findByText(/Choisissez au moins deux biens/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('tells an ad that is gone from an answer that failed', async () => {
    show([makeFavorite('a1', { price: 111_000 }), makeFavorite('a2')], 'a1,a2', {
      // a1: unknown everywhere (404). a2: a server in trouble.
      '/api/v1/listings/a2': DOWN,
      '/api/v1/listings/a2/budget': DOWN,
      '/api/v1/listings/a2/environs': DOWN,
    })
    await waitFor(() => {
      const [a1, a2] = screen.getAllByRole('columnheader')
      expect(a1).toHaveTextContent('Annonce introuvable')
      expect(a2).not.toHaveTextContent('Annonce introuvable')
    })
    await says(/^Prix$/, /^111\s000\s€/, /^250\s000\s€$/)
    await says(/^Pièces$/, /^Non renseigné$/, /^Indisponible pour le moment$/)
    await says(/^Mensualité/, /^Non calculée$/, /^Indisponible pour le moment$/)
    await says(/^Gare/, /^Non renseigné$/, /^Indisponible pour le moment$/)
    expect(screen.getAllByText('Annonce introuvable')).toHaveLength(1)
  })

  it('greys the photo of an ad that was taken down, and says so', async () => {
    const images = ['https://img.leboncoin.fr/1.jpg']
    const { container } = show(SALES, 'a1,a2', {
      ...TWO,
      '/api/v1/listings/a1': () => ({ body: detail('a1', { images, removed_at: SEEN }) }),
      '/api/v1/listings/a2': () => ({ body: detail('a2', { images }) }),
    })
    expect(await screen.findByText('Annonce retirée')).toBeInTheDocument()
    await waitFor(() => expect(container.querySelectorAll('img')).toHaveLength(2))
    const [gone, there] = container.querySelectorAll('img')
    expect(gone).toHaveClass('grayscale')
    expect(there).not.toHaveClass('grayscale')
    expect(screen.queryByText('Annonce introuvable')).not.toBeInTheDocument()
  })

  it.each([
    ['for_sale', ['Prix', 'Votre offre', 'Votre note', 'Visite']],
    ['for_rent', ['Loyer', 'Votre note', 'Visite']],
  ] as const)('waits for each answer, then says which did not come (%s)', async (kind, own) => {
    const hold = holdReplies()
    const down = async () => {
      await hold.reply(null)()
      return DOWN()
    }
    show(
      SALES.map((f) => ({ ...f, kind })),
      'a1,a2',
      { '/api/v1/listings/*': down },
    )
    await row(/^Pièces$/)
    // A line still waiting says nothing yet, and above all not that the ad is silent.
    expect(screen.queryByText('Non renseigné')).not.toBeInTheDocument()
    expect(screen.queryByText('Indisponible pour le moment')).not.toBeInTheDocument()
    hold.release()
    // All but the stage and what the favourite itself holds.
    const waiting = screen.getAllByRole('rowheader').length - 1 - own.length
    await waitFor(() =>
      expect(screen.getAllByText('Indisponible pour le moment')).toHaveLength(2 * waiting),
    )
  })
})
