import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { SavedSearch } from '../../api/client'
import type { Coverage } from '../../api/map'
import { COVERAGE } from '../../test/mapFixtures'
import { PanelProviders } from '../../test/PanelProviders'
import { holdReplies, stubApi } from '../../test/utils'
import { CoverageBlock } from './CoverageBlock'
import { CoverageLine } from './CoverageLine'
import { ago, delay, followQuery, follows, fullReadLine } from './wording'

const HOUR = 3600
const DAY = 24 * HOUR
const BY_CODE = 'GET /api/v1/map/coverage/54395'
const BY_CITY = 'GET /api/v1/listings/coverage'
const SEARCHES = 'GET /api/v1/me/searches'

const saved = (extra: Partial<SavedSearch> = {}): SavedSearch => ({
  id: 's1',
  name: 'Nancy',
  query: 'city=Nancy',
  created_at: 1,
  alert_new: true,
  alert_price_drop: false,
  alert_email: false,
  watch: false,
  watch_every_h: 24,
  watched_at: null,
  ...extra,
})

beforeEach(() => {
  // `now` only: the timers of the queries and of the clicks stay real.
  vi.useFakeTimers({ toFake: ['Date'], now: COVERAGE.read_at! * 1000 + 3.5 * HOUR * 1000 })
})
afterEach(() => {
  vi.useRealTimers()
})

function block(extra: Partial<Coverage> = {}, searches: SavedSearch[] = [], more = {}) {
  const spy = stubApi({
    [BY_CODE]: () => ({ body: { ...COVERAGE, ...extra } }),
    [SEARCHES]: () => ({ body: searches }),
    ...more,
  })
  render(<CoverageBlock insee="54395" kind={extra.kind ?? 'for_sale'} />, {
    wrapper: PanelProviders,
  })
  return spy
}
const region = () => screen.getByRole('region', { name: 'Suivi des annonces' })
const follow = () => screen.findByRole('button', { name: 'Suivre cette ville' })
const fact = (label: string) => screen.getByText(label).nextElementSibling

describe('the proof', () => {
  it('of a followed town: verdict, readings, sources, delay and comparables', async () => {
    const spy = block()
    expect(await screen.findByText('Ville bien suivie')).toBeVisible()
    expect(fact('Dernière lecture')).toHaveTextContent('il y a 3 h')
    expect(fact('Lue en entier')).toHaveTextContent('12 déc., toute la ville : 57 annonces')
    expect(fact('Annonces suivies')).toHaveTextContent(
      /^Leboncoin 55 · SeLoger 2, dont 4 nouvelles en 7 jours$/,
    )
    expect(fact('Délai habituel')).toHaveTextContent('4 h entre la mise en ligne et la lecture')
    expect(fact('Comparables')).toHaveTextContent(/^1.204 ventes notariées \(DVF\)$/)
    expect(screen.getByText('Ce que ce suivi ne voit pas').closest('details')).toHaveTextContent(
      'mesuré sur Leboncoin',
    )
    expect(region()).not.toHaveTextContent('peuvent manquer')
    const asked = spy.mock.calls.map(([r]) => new URL((r as Request).url))
    expect(asked.find((u) => u.pathname.includes('coverage'))?.search).toBe('?kind=for_sale')
    // Followed by Arpent already: nothing to click.
    await waitFor(() => expect(asked.length).toBeGreaterThan(0))
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('of a town read in part: each thing missing, one new ad, rents', async () => {
    block({
      kind: 'for_rent',
      status: 'partial',
      missing: ['full_read', 'fresh'],
      full_read: null,
      delay_hours: null,
      new_ads: 1,
      comparables: 1,
    })
    expect(await screen.findByText('Ville suivie en partie')).toBeVisible()
    expect(region()).toHaveTextContent('n’a pas été lue en entier depuis 30 jours')
    expect(region()).toHaveTextContent('Rien n’y a été lu depuis 48 heures')
    expect(fact('Lue en entier')).toHaveTextContent('pas encore')
    expect(fact('Annonces suivies')).toHaveTextContent('dont 1 nouvelle en 7 jours')
    expect(fact('Comparables')).toHaveTextContent('1 loyer relevé depuis un an')
    expect(screen.queryByText('Délai habituel')).not.toBeInTheDocument()
  })

  it.each([
    ['for_sale', 1, '1 vente notariée (DVF)'],
    ['for_rent', 2, '2 loyers relevés depuis un an'],
  ] as const)('counts what prices are compared with (%s, %d)', async (kind, comparables, said) => {
    block({ kind, comparables })
    expect(await screen.findByText('Ville bien suivie')).toBeVisible()
    expect(fact('Comparables')).toHaveTextContent(said)
  })

  it('of a town never read: an empty list proves nothing', async () => {
    block({
      status: 'none',
      missing: ['full_read', 'fresh'],
      read_at: null,
      full_read: null,
      sources: [],
      new_ads: 0,
    })
    expect(await screen.findByText('Ville pas encore suivie')).toBeVisible()
    expect(region()).toHaveTextContent('ne veut pas dire « rien à vendre »')
    expect(region()).not.toHaveTextContent('30 jours')
    expect(fact('Dernière lecture')).toHaveTextContent('jamais')
    expect(fact('Annonces suivies')).toHaveTextContent(/^aucune en ligne$/)
  })

  it('waits, and says when it cannot tell', async () => {
    const { reply, release } = holdReplies()
    stubApi({ [BY_CODE]: async () => ({ ...(await reply(null)()), status: 503 }) })
    render(<CoverageBlock insee="54395" kind="for_sale" />, { wrapper: PanelProviders })
    expect(screen.getByRole('status', { name: 'Chargement du suivi…' })).toBeInTheDocument()
    release()
    expect(await screen.findByText('Suivi indisponible pour le moment.')).toBeVisible()
  })
})

describe('« Suivre cette ville »', () => {
  const partial = { status: 'partial', missing: ['fresh'] } as const

  it('saves the search of every rental of the town, with its alert', async () => {
    let sent: unknown
    block({ ...partial, missing: ['fresh'], kind: 'for_rent' }, [], {
      'POST /api/v1/me/searches': async (_: URL, request: Request) => {
        sent = await request.json()
        return { body: saved({ query: 'city=Nancy&kind=for_rent' }) }
      },
    })
    await userEvent.click(await follow())
    expect(sent).toEqual({
      name: 'Locations à Nancy',
      query: 'city=Nancy&kind=for_rent',
      watch: false,
      alert_new: true,
      alert_price_drop: false,
      alert_email: false,
      watch_every_h: 24,
    })
    expect(await screen.findByText(/^Vous suivez cette ville/)).toBeVisible()
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
  })

  it('promises a daily reading only where there is one', async () => {
    block({ ...partial, missing: ['fresh'], daily_reading: true })
    await follow()
    expect(region()).toHaveTextContent('Arpent lira chaque jour ses annonces les plus récentes')
  })

  it('else promises a notification, and shows a refusal', async () => {
    block({ ...partial, missing: ['fresh'] }, [], {
      'POST /api/v1/me/searches': () => ({ status: 409, body: { detail: 'au plus 100 recherches' } }),
    })
    await userEvent.click(await follow())
    expect(region()).toHaveTextContent('quand Arpent y lira une nouvelle annonce')
    expect(await screen.findByRole('alert')).toHaveTextContent('au plus 100 recherches')
  })

  it('names the town of an arrondissement, as the ads do', async () => {
    let sent: { name?: string; query?: string } = {}
    block({ ...partial, missing: ['fresh'], name: 'Lyon 3e Arrondissement' }, [], {
      'POST /api/v1/me/searches': async (_: URL, request: Request) => {
        sent = (await request.json()) as typeof sent
        return { body: saved({ query: 'city=Lyon' }) }
      },
    })
    await userEvent.click(await follow())
    expect(sent).toMatchObject({ name: 'Ventes à Lyon', query: 'city=Lyon' })
    expect(await screen.findByText(/^Vous suivez cette ville/)).toBeVisible()
  })

  it.each([
    [saved(), true],
    [saved({ query: 'city=nancy&sort=recent&vue=carte' }), true],
    [saved({ alert_new: false }), false],
    [saved({ query: 'city=Nancy&price_max=200000' }), false],
    [saved({ query: 'city=Nancy&kind=for_rent' }), false],
    [saved({ query: 'city=Metz' }), false],
    [saved({ query: '' }), false],
  ])('knows a town already followed (%#)', (search, known) => {
    expect(follows(search, 'Nancy', 'for_sale')).toBe(known)
  })

  it('saves what it later recognises', () => {
    for (const kind of ['for_sale', 'for_rent'] as const)
      expect(follows(saved({ query: followQuery('La Ciotat', kind) }), 'La Ciotat', kind)).toBe(true)
  })
})

describe('the line above a town’s ads', () => {
  it('gives the verdict, the rest unfolds', async () => {
    const spy = stubApi({ [BY_CITY]: () => ({ body: COVERAGE }) })
    render(<CoverageLine city="Nancy" kind="for_rent" />, { wrapper: PanelProviders })
    const line = await screen.findByRole('region', { name: 'Suivi des annonces : Nancy' })
    expect(line.querySelector('summary')).toHaveTextContent(
      'Ville bien suivielue il y a 3 hVoir la preuve',
    )
    expect(fact('Comparables')).not.toBeVisible()
    await userEvent.click(screen.getByText('Voir la preuve'))
    expect(fact('Comparables')).toBeVisible()
    const url = new URL((spy.mock.calls[0]![0] as Request).url)
    expect(url.search).toBe('?city=Nancy&kind=for_rent')
  })

  it('has no date for a town never read, and nothing at all when it fails', async () => {
    stubApi({ [BY_CITY]: () => ({ body: { ...COVERAGE, status: 'none', read_at: null } }) })
    const { container, unmount } = render(<CoverageLine city="Nancy" kind="for_sale" />, {
      wrapper: PanelProviders,
    })
    expect(await screen.findByText('Ville pas encore suivie')).toBeVisible()
    expect(container.querySelector('summary')).not.toHaveTextContent('lue')
    unmount()
    const spy = stubApi({ [BY_CITY]: () => ({ status: 503, body: {} }) })
    const failed = render(<CoverageLine city="Nancy" kind="for_sale" />, { wrapper: PanelProviders })
    await waitFor(() => expect(spy).toHaveBeenCalled())
    expect(failed.container).toBeEmptyDOMElement()
  })
})

describe('wording', () => {
  it.each([
    [-5, 'il y a moins d’une heure'],
    [HOUR - 1, 'il y a moins d’une heure'],
    [HOUR, 'il y a 1 h'],
    [2 * DAY - 1, 'il y a 47 h'],
    [2 * DAY, 'il y a 2 jours'],
    [3 * DAY - 1, 'il y a 2 jours'],
  ])('ago(%d s)', (seconds, text) => {
    expect(ago(1_000_000 - seconds, 1_000_000)).toBe(text)
  })

  it.each([
    [0.9, 'moins d’une heure'],
    [1, '1 h'],
    [47.4, '47 h'],
    [48, '2 jours'],
    [84, '4 jours'],
  ])('delay(%d h)', (hours, text) => {
    expect(delay(hours)).toBe(text)
  })

  it('says which area a whole reading covered', () => {
    const at = COVERAGE.full_read!.at
    const read = { at, area_value: '54', read: 1, announced: 1 }
    expect(fullReadLine({ ...read, area: 'department' })).toBe(
      '12 déc., tout le département 54 : 1 annonce',
    )
    expect(fullReadLine({ ...read, area: 'zipcode', area_value: '54000', announced: null })).toBe(
      '12 déc., tout le code postal 54000',
    )
  })
})
