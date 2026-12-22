import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { Environs, ListingBudget, ListingCard, ListingDetail } from '../../api/client'
import { bestOf } from '../../lib/comparison'
import { makeCard, makeEnvirons, makeFavorite } from '../../test/utils'
import { rowsFor, type Column } from './rows'

type Kind = 'for_sale' | 'for_rent'
type Known = {
  card?: Partial<ListingCard>
  favorite?: Partial<Column['favorite']>
  detail?: Partial<ListingDetail>
  budget?: Partial<ListingBudget>
  environs?: Partial<Environs>
}

/** An ad compared, with only the answers given: nothing asked of the server otherwise. */
function ad({ card, favorite, detail, budget, environs }: Known = {}): Column {
  const answer = <T,>(data?: unknown) => ({ data: data as T, loading: false, failed: false })
  return {
    favorite: makeFavorite('a1', favorite),
    card: makeCard('a1', card),
    detail: answer(detail),
    budget: answer(budget),
    environs: answer(environs && makeEnvirons('a1', environs)),
  }
}

const row = (label: string, kind: Kind = 'for_sale') =>
  rowsFor(kind, true).find((r) => r.label === label)!

/** What a line shows for an ad; null when it has nothing to say. */
function cell(label: string, known: Known, kind?: Kind): HTMLElement | null {
  const content = row(label, kind).cell(ad(known))
  return content === null ? null : render(<div>{content}</div>).container
}

/** The mark each ad gets on a line, null for none. */
function marks(label: string, ads: Known[], kind?: Kind): (string | null)[] {
  const best = row(label, kind).best!
  return bestOf(
    ads.map((known) => best.value(ad(known))),
    best.is,
  ).map((won) => (won ? best.word : null))
}

const places = (key: string, radius_m: number, ...metres: number[]) => ({
  key,
  label: key,
  radius_m,
  count: metres.length,
  nearest: metres.map((distance_m) => ({ distance_m })),
})

const risk = (status: Environs['risks'][number]['status'], extra = {}) => ({
  ...makeEnvirons('a1').risks[0]!,
  kind: `${status}-${JSON.stringify(extra)}`,
  status,
  level: null,
  ...extra,
})

const rents = (...medians: (number | null)[]) =>
  ({ rents: { summaries: medians.map((median) => ({ median })) } }) as unknown as ListingDetail

describe('rowsFor', () => {
  it('has nothing to compare on a car', () => {
    expect(rowsFor('car', true)).toEqual([])
  })

  it('keeps the follow-up lines for favourites, without an offer on a rent', () => {
    const labels = (kind: Kind, tracked: boolean) => rowsFor(kind, tracked).map((r) => r.label)
    const added = (kind: Kind) =>
      labels(kind, true).filter((label) => !labels(kind, false).includes(label))
    expect(added('for_sale')).toEqual(['Visite', 'Votre offre', 'Votre note'])
    expect(added('for_rent')).toEqual(['Visite', 'Votre note'])
  })

  it('ranks only the lines where one end is better for anyone, and says which', () => {
    const ends = (kind: Kind) =>
      Object.fromEntries(rowsFor(kind, true).flatMap((r) => (r.best ? [[r.label, r.best.is]] : [])))
    const common = { DPE: 'high', Gare: 'low', École: 'low' }
    expect(ends('for_sale')).toEqual({
      Prix: 'low',
      'Prix au m²': 'low',
      'Écart au marché': 'high',
      Mensualité: 'low',
      ...common,
    })
    expect(ends('for_rent')).toEqual({
      Loyer: 'low',
      'Loyer au m²': 'low',
      'Écart au marché': 'high',
      'Revenu net nécessaire': 'low',
      ...common,
    })
  })
})

describe('the price lines', () => {
  it('says nothing of a price that is not given', () => {
    expect(cell('Prix', { card: { price: null } })).toBeNull()
    expect(cell('Loyer', { card: { price: null } }, 'for_rent')).toBeNull()
  })

  it('shows a price that compares with nothing, why, and never marks it', () => {
    const annuity = { card: { price: 90_000, price_warning: 'Viager' } }
    expect(cell('Prix', annuity)).toHaveTextContent(/^90\s000\s€\s?Viager · non comparable$/)
    expect(marks('Prix', [annuity, { card: { price: 300_000 } }, {}])).toEqual([
      null,
      null,
      'Le plus bas',
    ])
  })

  it('ranks the price per m² of homes, not of a plot nor of a parking space', () => {
    const at = (price_per_sqm: number, property_type: string | null) => ({
      card: { price_per_sqm, property_type },
    })
    expect(
      marks('Prix au m²', [
        at(120, 'land'),
        at(900, 'parking'),
        at(3200, 'house'),
        at(3100, null),
        at(4000, 'apartment'),
      ]),
    ).toEqual([null, null, null, 'Le plus bas', null])
  })

  it('leaves an ad without a rent per m² out of the ranking', () => {
    const at = (price_per_sqm: number | null) => ({ card: { price_per_sqm } })
    expect(marks('Loyer au m²', [at(null), at(18.02), at(18)], 'for_rent')).toEqual([
      null,
      null,
      'Le plus bas',
    ])
  })

  it('ranks a rent against the rents asked around, when both are known', () => {
    const at = (price: number | null, detail?: Partial<ListingDetail>) => ({
      card: { price },
      detail,
    })
    expect(
      marks(
        'Écart au marché',
        [
          at(900, rents(null, 1000)),
          at(800, rents(1000, 700)),
          at(null, rents(1000)),
          at(100, rents(null)),
          at(100, { rents: null }),
          at(100),
        ],
        'for_rent',
      ),
    ).toEqual([null, 'Le plus bas', null, null, null, null])
    expect(cell('Écart au marché', at(null, rents(1000)), 'for_rent')).toBeNull()
  })

  it('ranks the income a rent asks for, and what a loan costs a month', () => {
    const rent = (income_required: number) => ({
      budget: { rent: { income_required } } as Partial<ListingBudget>,
    })
    const loan = (monthly_payment: number) => ({
      budget: { purchase: { monthly_payment } } as Partial<ListingBudget>,
    })
    // The third: a budget with no figure in it. The last: no budget.
    const none = { budget: { rent: null, purchase: null } }
    expect(marks('Revenu net nécessaire', [rent(3000), rent(2700), none, {}], 'for_rent')).toEqual([
      null,
      'Le plus bas',
      null,
      null,
    ])
    expect(marks('Mensualité', [loan(1236), loan(1545), none, {}])).toEqual([
      'La plus basse',
      null,
      null,
      null,
    ])
  })

  it('has no price history to tell without one', () => {
    expect(cell('Évolution du prix', {})).toBeNull()
    expect(cell('Évolution du prix', { detail: { price_history: [] } })).toBeNull()
  })
})

describe('the ad itself', () => {
  it('marks the best energy class, in either case, G included', () => {
    const at = (dpe: string | null) => ({ card: { dpe } })
    expect(marks('DPE', [at('D'), at('b'), at(null), at('G')])).toEqual([
      null,
      'Le meilleur',
      null,
      null,
    ])
    // G is known, so F beats it; an unknown class is beaten by none.
    expect(marks('DPE', [at('G'), at('F')])).toEqual([null, 'Le meilleur'])
    expect(marks('DPE', [at('F'), at(null)])).toEqual([null, null])
  })

  it('says how long it has been online, and when it was taken down', () => {
    const online = (days_online: number | null) =>
      ({ listing: { days_online } }) as Partial<ListingDetail>
    const removed_at = Date.UTC(2026, 10, 3, 12) / 1000
    expect(cell('En ligne', { detail: online(12) })).toHaveTextContent(/^12 jours$/)
    expect(cell('En ligne', { detail: online(12), card: { removed_at } })).toHaveTextContent(
      /^12 jours\s?retirée le 3 nov\. 2026$/,
    )
    expect(cell('En ligne', { detail: online(null), card: { removed_at } })).toBeNull()
  })
})

describe('the distances', () => {
  const stored = (station_m: number | null, ecole_m: number | null = null) => ({
    card: { proximity: { station_m, ecole_m } as ListingCard['proximity'] },
  })

  it('ranks them as they are shown: to the metre, then to the hundred', () => {
    const marked = (...metres: (number | null)[]) =>
      marks(
        'Gare',
        metres.map((m) => stored(m)),
      )
    expect(marked(149, 130)).toEqual([null, 'La plus proche'])
    expect(marked(149.4, 148.6)).toEqual([null, null])
    // 2,4 km both, then 2,4 km and 2,5 km.
    expect(marked(2440, 2360)).toEqual([null, null])
    expect(marked(2440, 2460, null)).toEqual(['La plus proche', null, null])
  })

  it('takes the school stored with the ad, else the nearest one found around', () => {
    const around = {
      environs: {
        schools: [
          places('high_school', 3000, 50),
          places('nursery_school', 1000, 700, 640),
          places('primary_school', 1500, 820),
        ],
      },
    }
    expect(cell('École', { ...stored(null, 210), ...around })).toHaveTextContent(/^210 m$/)
    expect(cell('École', around)).toHaveTextContent(/^640 m$/)
    expect(marks('École', [around, stored(null, 210), {}])).toEqual([null, 'La plus proche', null])
  })

  it('says how far it looked when there is none', () => {
    const none = {
      environs: { schools: [places('nursery_school', 1000), places('primary_school', 1500)] },
    }
    expect(cell('École', none)).toHaveTextContent(/^Aucune à moins de 1,5 km$/)
    expect(cell('École', { environs: { schools: [] } })).toBeNull()
    expect(cell('École', {})).toBeNull()
  })
})

describe('the risks', () => {
  const risks = (...lines: Environs['risks']) =>
    cell('Risques à regarder', { environs: { risks: lines } })

  it('lists the high ones only, each with its level apart', () => {
    const shown = risks(
      risk('high', { label: 'Argiles', level: 'Exposition forte' }),
      risk('high', { label: 'Radon' }),
      risk('low', { label: 'Séisme' }),
      risk('none', { label: 'Inondation' }),
    )
    expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'ArgilesExposition forte',
      'Radon',
    ])
    expect(screen.getByText('Exposition forte')).toBeInTheDocument()
    // Every risk is known: nothing is said of the others.
    expect(shown).toHaveTextContent(/^Argiles\s?Exposition forte\s?Radon$/)
  })

  it('says there is none to look at, and how many are not known', () => {
    expect(risks(risk('none'), risk('low'))).toHaveTextContent(/^Aucun à regarder de près$/)
    expect(risks(risk('none'), risk('unknown'), risk('error'))).toHaveTextContent(
      /^Aucun à regarder de près\s?2 risques non renseignés$/,
    )
  })

  it('does not call an ad free of risks when none is known', () => {
    expect(risks(risk('unknown'), risk('error'))).toHaveTextContent(/^2 risques non renseignés$/)
    expect(risks()).toBeNull()
    expect(cell('Risques à regarder', {})).toBeNull()
  })
})

describe('what the reader wrote', () => {
  it('shows the visit on the reader’s clock', () => {
    const visit_at = new Date(2027, 0, 9, 14, 30).getTime() / 1000
    expect(cell('Visite', { favorite: { visit_at } })).toHaveTextContent(/9 janv\. 2027.*14:30/)
    expect(cell('Visite', { favorite: { visit_at: null } })).toBeNull()
  })

  it('shows the note without the blanks around it, and a blank one as none', () => {
    const note = cell('Votre note', { favorite: { note: '\n Bien exposé\nau calme \n' } })
    expect(note!.textContent).toBe('Bien exposé\nau calme')
    expect(cell('Votre note', { favorite: { note: ' \n' } })).toBeNull()
  })
})
