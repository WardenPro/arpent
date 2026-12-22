import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, renderHook, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ListingFull, ListingOffer, OfferAdvice } from '../../api/client'
import { useListingOffer } from '../../api/listings'
import { makeCard, renderPage, sent, stubApi } from '../../test/utils'
import { OfferBlock } from './OfferBlock'

const OFFER = '/api/v1/listings/a1/offer'

function advised(extra: Partial<OfferAdvice> = {}): ListingOffer {
  return {
    listing_id: 'a1',
    status: 'advice',
    reason: null,
    advice: {
      opening: 194000,
      target: 200000,
      ceiling: 205000,
      price: 230000,
      position: 'above',
      gap_pct: 15,
      verdict: 'Prix affiché 15 % au-dessus des ventes proches.',
      confidence: 'high',
      n_sales: 40,
      radius_m: 300,
      margin_pct: 3,
      works: 0,
      lines: [
        {
          key: 'sales',
          label: 'Ventes proches',
          amount: 200500,
          detail: 'Médiane de 40 ventes.',
          source: 'Ventes DVF',
          assumed: false,
        },
        {
          key: 'works',
          label: 'Travaux',
          amount: null,
          detail: 'Saisissez un montant.',
          source: null,
          assumed: false,
        },
        {
          key: 'time',
          label: 'Durée en ligne',
          amount: null,
          detail: 'Rien de plus à déduire.',
          source: 'Dates de l’annonce',
          assumed: true,
        },
        {
          key: 'cuts',
          label: '1 baisse déjà faite',
          amount: null,
          detail: 'Déjà dans le prix affiché.',
          source: 'Historique du prix',
          assumed: false,
        },
        {
          key: 'rounding',
          label: 'Arrondi',
          amount: -500,
          detail: 'À un montant rond.',
          source: null,
          assumed: false,
        },
      ],
      checks: ['Demandez ce qui justifie ce prix.'],
      assumptions: ['Estimation, pas une expertise.', 'Hors frais de notaire.'],
      ...extra,
    },
  }
}

const refused = (reason: string): ListingOffer => ({
  listing_id: 'a1',
  status: 'refused',
  reason,
  advice: null,
})

const block = (extra: Partial<ListingFull> = {}) =>
  renderPage(<OfferBlock listing={makeCard('a1', extra) as ListingFull} />)

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

const text = (el: Element | null | undefined) => el?.textContent?.replace(/\s/g, ' ')
const asked = (spy: ReturnType<typeof stubApi>) => sent(spy).filter((r) => r.includes('/offer'))

describe('OfferBlock', () => {
  it.each(['for_rent', 'car'] as const)('shows and asks nothing for %s', (kind) => {
    const spy = stubApi({ [OFFER]: () => ({ body: advised() }) })
    const { container } = block({ kind })
    expect(container).toBeEmptyDOMElement()
    expect(asked(spy)).toEqual([])
  })

  it('shows its skeleton, and no field yet, while the figures load', () => {
    stubApi({ [OFFER]: () => new Promise<never>(() => {}) })
    block()
    expect(screen.getByRole('status', { name: 'Chargement du prix d’offre' })).toBeInTheDocument()
    expect(screen.queryByLabelText('Travaux à prévoir (€)')).not.toBeInTheDocument()
  })

  it('says it is unavailable when the server fails', async () => {
    stubApi({ [OFFER]: () => ({ status: 503, body: { detail: 'x' } }) })
    block()
    expect(await screen.findByText('Prix d’offre indisponible pour le moment.')).toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('gives the range, its basis, every line, the checks and the assumptions', async () => {
    const spy = stubApi({ [OFFER]: () => ({ body: advised() }) })
    block()
    await screen.findByText('Première offre')
    const answer = screen.getByRole('status')
    const figure = (label: string) => text(within(answer).getByText(label).nextElementSibling)
    expect(figure('Première offre')).toBe('194 000 €')
    expect(figure('Offre visée')).toBe('200 000 €')
    expect(figure('À ne pas dépasser')).toBe('205 000 €')
    expect(answer).toHaveTextContent('Prix affiché 15 % au-dessus des ventes proches.')
    expect(text(answer)).toContain(
      'Estimation, pas une expertise · confiance haute · 40 ventes comparables à moins de 300 m',
    )
    expect(answer).not.toHaveTextContent('le prix affiché')
    expect(asked(spy)).toEqual([`GET ${OFFER}`])

    const lines = within(screen.getByRole('list', { name: 'Détail du calcul' }))
      .getAllByRole('listitem')
      .map(text)
    expect(lines).toEqual([
      'Ventes prochesMédiane de 40 ventes. Source : Ventes DVF.200 500 €',
      'TravauxSaisissez un montant.non compté',
      'Durée en lignehypothèseRien de plus à déduire. Source : Dates de l’annonce.non compté',
      '1 baisse déjà faiteDéjà dans le prix affiché. Source : Historique du prix.déjà compté',
      'ArrondiÀ un montant rond.−500 €',
      'Offre visée200 000 €',
    ])
    expect(screen.getByRole('list', { name: 'À vérifier avant d’offrir' })).toHaveTextContent(
      'Demandez ce qui justifie ce prix.',
    )
    expect(screen.getByRole('list', { name: 'Hypothèses du calcul' })).toHaveTextContent(
      'Hors frais de notaire.',
    )
  })

  it('says a single sale in the singular', async () => {
    stubApi({ [OFFER]: () => ({ body: advised({ n_sales: 1 }) }) })
    block()
    await screen.findByText('Première offre')
    expect(text(screen.getByRole('status'))).toContain('· 1 vente comparable à moins de 300 m')
  })

  it('keeps the offer under its ad in the cache, as the rest of what is known of it', async () => {
    stubApi({ [OFFER]: () => ({ body: advised() }) })
    const client = newClient()
    renderPage(<OfferBlock listing={makeCard('a1') as ListingFull} />, { client })
    await screen.findByText('Première offre')
    expect(client.getQueriesData({ queryKey: ['listing', 'a1', 'offer'] })).toEqual([
      [['listing', 'a1', 'offer', null], advised()],
    ])
  })

  it('keeps the figures on screen while the works load, never those of another ad', async () => {
    stubApi({
      [OFFER]: (url: URL) =>
        url.searchParams.has('works') ? new Promise<never>(() => {}) : { body: advised() },
      '/api/v1/listings/b2/offer': () => new Promise<never>(() => {}),
    })
    const client = newClient()
    const { result, rerender } = renderHook(
      ({ id, works }: { id: string; works: number | null }) => useListingOffer(id, works),
      {
        initialProps: { id: 'a1', works: null as number | null },
        wrapper: ({ children }) => (
          <QueryClientProvider client={client}>{children}</QueryClientProvider>
        ),
      },
    )
    await waitFor(() => expect(result.current.data).toEqual(advised()))
    rerender({ id: 'a1', works: 5000 })
    expect(result.current.isPlaceholderData).toBe(true)
    expect(result.current.data).toEqual(advised())
    rerender({ id: 'b2', works: null })
    expect(result.current.data).toBeUndefined()
  })

  it('gives one figure when nothing says to go under the asking price', async () => {
    const at = { opening: 230000, target: 230000, ceiling: 230000, checks: [] }
    stubApi({ [OFFER]: () => ({ body: advised(at) }) })
    block()
    const answer = await screen.findByText('le prix affiché')
    expect(text(answer.parentElement)).toBe('Offre visée230 000 €le prix affiché')
    expect(screen.queryByText('Première offre')).not.toBeInTheDocument()
    expect(screen.queryByText('À vérifier avant d’offrir')).not.toBeInTheDocument()
  })

  it('does not call a single lower figure the asking price', async () => {
    const one = { opening: 200000, target: 200000, ceiling: 200000 }
    stubApi({ [OFFER]: () => ({ body: advised(one) }) })
    block()
    await screen.findByRole('status')
    await screen.findByText('Comment on y arrive')
    expect(screen.queryByText('le prix affiché')).not.toBeInTheDocument()
  })

  it('says why there is no price, without a field that would change nothing', async () => {
    stubApi({ [OFFER]: () => ({ body: refused('Surface absente de l’annonce.') }) })
    block()
    expect(await screen.findByText('Pas de prix conseillé pour ce bien')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Surface absente de l’annonce.')
    expect(screen.queryByLabelText('Travaux à prévoir (€)')).not.toBeInTheDocument()
    expect(screen.queryByText('Comment on y arrive')).not.toBeInTheDocument()
  })

  it('asks again with the works, and keeps the field when they are too much', async () => {
    const user = userEvent.setup()
    const spy = stubApi({
      [OFFER]: (url: URL) => ({
        body: url.searchParams.has('works') ? refused('Travaux trop lourds.') : advised(),
      }),
    })
    block()
    const field = await screen.findByLabelText('Travaux à prévoir (€)')
    await user.type(field, '150000')
    expect(await screen.findByText('Travaux trop lourds.')).toBeInTheDocument()
    expect(asked(spy)).toEqual([`GET ${OFFER}`, `GET ${OFFER}?works=150000`])
    expect(field).toHaveValue(150000)
    // Emptied, it is « no amount » again, not zero euros.
    await user.clear(field)
    expect(await screen.findByText('Première offre')).toBeInTheDocument()
    // The kept figures show at once; the request that refreshes them leaves after.
    await waitFor(() => expect(asked(spy).at(-1)).toBe(`GET ${OFFER}`))
  })

  it('refuses an amount out of range, says why, and sends nothing', async () => {
    const user = userEvent.setup()
    const spy = stubApi({ [OFFER]: () => ({ body: advised() }) })
    block()
    const field = await screen.findByLabelText('Travaux à prévoir (€)')
    await user.type(field, '-5')
    await waitFor(() => expect(field).toBeInvalid())
    expect(field).toHaveAccessibleDescription('Travaux : un montant positif, en euros.')
    await new Promise((r) => setTimeout(r, 350))
    expect(asked(spy)).toEqual([`GET ${OFFER}`])
    expect(screen.getByText('Première offre')).toBeInTheDocument()
  })

  it('takes a billion euros of works, and not one more', async () => {
    stubApi({ [OFFER]: () => ({ body: advised() }) })
    block()
    const field = await screen.findByLabelText('Travaux à prévoir (€)')
    fireEvent.change(field, { target: { value: '1000000000' } })
    expect(field).toHaveAttribute('aria-invalid', 'false')
    fireEvent.change(field, { target: { value: '1000000001' } })
    expect(field).toHaveAttribute('aria-invalid', 'true')
  })

  it('does not reload the page when Enter is pressed in the field', async () => {
    stubApi({ [OFFER]: () => ({ body: advised() }) })
    block()
    const form = await screen.findByRole('form', { name: 'Travaux à prévoir' })
    const submit = new Event('submit', { bubbles: true, cancelable: true })
    form.dispatchEvent(submit)
    expect(submit.defaultPrevented).toBe(true)
  })
})
