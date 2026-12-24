import { QueryClient } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { ReactElement } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ListingFull, ListingOffer, Me } from '../api/client'
import { AgentsPage } from '../features/agents/AgentsPage'
import { ChatPage } from '../features/chat/ChatPage'
import { DocumentsPage } from '../features/documents/DocumentsPage'
import { HomePage } from '../features/home/HomePage'
import { OfferBlock } from '../features/listings/OfferBlock'
import { SaveSearchDialog } from '../features/listings/SaveSearchDialog'
import { NotificationsPage } from '../features/notifications/NotificationsPage'
import {
  FREE_ME,
  freeMonth,
  holdReplies,
  makeAgent,
  makeCard,
  makeDocument,
  makeMessage,
  ME,
  MONTH,
  renderPage,
  sent,
  stubApi,
} from '../test/utils'

afterEach(() => vi.restoreAllMocks())

/** The page as a signed-in person sees it: their account is known, as in the app. */
function open(ui: ReactElement, me: Me = FREE_ME, at: { path?: string; route?: string } = {}) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['me'], me)
  return renderPage(ui, { client, ...at })
}

const lock = (name: string) => screen.getByRole('region', { name })
const plans = (el: HTMLElement) =>
  within(el).getByRole('link', { name: 'Voir l’abonnement, 5 € par mois' })

describe('the suggested offer price of a free account', () => {
  const OFFER = '/api/v1/listings/a1/offer'
  const advice = {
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
      lines: [],
      checks: [],
      assumptions: [],
    },
  } as unknown as ListingOffer
  const ad = (extra = {}) => <OfferBlock listing={makeCard('a1', extra) as ListingFull} />
  const TRY = 'Voir le prix d’offre de ce bien'
  const chosen = (id: string): Me => ({
    ...FREE_ME,
    plan: { ...FREE_ME.plan, offer_listing_id: id },
  })

  it('is one button, that spends the only one on this ad', async () => {
    const hold = holdReplies()
    const spy = stubApi({ [`POST ${OFFER}`]: hold.reply(advice) })
    const { client } = open(ad())
    expect(screen.getByRole('heading', { name: 'Prix d’offre conseillé' })).toBeVisible()
    expect(screen.getByText(/Offert pour un seul bien, celui de votre choix/)).toBeVisible()
    expect(plans(document.body)).toHaveAttribute('href', '/tarifs')
    const button = screen.getByRole('button', { name: TRY })
    await userEvent.click(button)
    expect(button).toBeDisabled()
    hold.release()
    expect(await screen.findByText('Prix affiché 15 % au-dessus des ventes proches.')).toBeVisible()
    expect(screen.queryByRole('button', { name: TRY })).toBeNull()
    expect(sent(spy).filter((r) => r === `POST ${OFFER}`)).toHaveLength(1)
    expect(client.getQueryData<Me>(['me'])?.plan).toEqual({
      ...FREE_ME.plan,
      offer_listing_id: 'a1',
    })
  })

  it('is not spent by an ad with no price to give', async () => {
    const none = { ...advice, status: 'unavailable', reason: 'Surface absente.', advice: null }
    stubApi({ [`POST ${OFFER}`]: () => ({ body: none }) })
    const { client } = open(ad())
    await userEvent.click(screen.getByRole('button', { name: TRY }))
    expect(await screen.findByText('Surface absente. Votre essai n’est pas utilisé.')).toBeVisible()
    expect(screen.queryByRole('button', { name: TRY })).toBeNull()
    expect(client.getQueryData(['me'])).toEqual(FREE_ME)
  })

  it('says why the server refused', async () => {
    stubApi({ [`POST ${OFFER}`]: () => ({ status: 402, body: { detail: 'Réservé.' } }) })
    open(ad())
    await userEvent.click(screen.getByRole('button', { name: TRY }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Réservé.')
    expect(screen.getByRole('button', { name: TRY })).toBeEnabled()
  })

  it('is read on the chosen ad, and locked on the others with the way back to it', async () => {
    const spy = stubApi({ [`GET ${OFFER}`]: () => ({ body: advice }) })
    open(ad(), chosen('a1')).unmount()
    open(ad(), chosen('b/2'))
    const locked = lock('Réservé aux abonnés, sur tous les biens')
    expect(locked).toHaveTextContent('Une première offre, une offre visée et un plafond')
    expect(locked).toHaveTextContent('Le vôtre, offert, est sur le bien que vous avez choisi.')
    expect(
      within(locked).getByRole('link', { name: 'le bien que vous avez choisi' }),
    ).toHaveAttribute('href', '/annonces/b%2F2')
    expect(plans(locked)).toHaveAttribute('href', '/tarifs')
    await waitFor(() =>
      expect(sent(spy).filter((r) => r.includes('/offer'))).toEqual([`GET ${OFFER}`]),
    )
  })

  it('shows nothing on a rental, and no padlock to a subscriber', async () => {
    stubApi({ [`GET ${OFFER}`]: () => ({ body: advice }) })
    const { container, unmount } = open(ad({ kind: 'for_rent' }))
    expect(container).toBeEmptyDOMElement()
    unmount()
    open(ad(), ME)
    expect(await screen.findByText('Prix affiché 15 % au-dessus des ventes proches.')).toBeVisible()
  })
})

describe('the documents of a free account', () => {
  it('stay readable and deletable, but no new one is taken nor read', async () => {
    stubApi({
      'GET /api/v1/documents': () => ({
        body: [makeDocument('compromis', { memory: true }), makeDocument('dpe')],
      }),
    })
    open(<DocumentsPage />)
    expect(plans(lock('Faire lire vos documents à l’assistant'))).toHaveAttribute('href', '/tarifs')
    expect(await screen.findByRole('link', { name: 'Télécharger compromis.pdf' })).toBeVisible()
    expect(screen.getByRole('button', { name: 'Supprimer compromis.pdf' })).toBeEnabled()
    expect(screen.queryByLabelText('Choisir un PDF')).toBeNull()
    expect(screen.queryByRole('link', { name: /^Analyser/ })).toBeNull()
    // The memory can be left, not entered.
    const [kept, out] = screen.getAllByRole('switch')
    expect(kept).toBeChecked()
    expect(kept).toBeEnabled()
    expect(out).not.toBeChecked()
    expect(out).toBeDisabled()
  })

  it('are not said to be missing when there is none', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/documents': hold.reply([]) })
    const { client } = open(<DocumentsPage />)
    hold.release()
    await waitFor(() => expect(client.isFetching({ queryKey: ['documents'] })).toBe(0))
    expect(lock('Faire lire vos documents à l’assistant')).toBeVisible()
    expect(screen.queryByText(/aucun document/)).toBeNull()
  })
})

describe('the agents of a free account', () => {
  const SCHEDULE = {
    id: 'sc1',
    agent_id: 'af',
    agent_name: 'L’Analyste foncier',
    question: 'Refais le point',
    model: null,
    days: [1],
    time: '08:00',
    tz: 'Europe/Paris',
    active: false,
    next_run_at: null,
    last_fired_at: null,
    skipped: null,
    last_run: null,
  }
  const agents = (schedules: unknown[]) =>
    stubApi({
      'GET /api/v1/agents': () => ({ body: [makeAgent('af', { name: 'L’Analyste foncier' })] }),
      'GET /api/v1/assistant/tools': () => ({ body: [] }),
      'GET /api/v1/assistant/models': () => ({ body: { models: [], problems: [] } }),
      'GET /api/v1/schedules': () => ({ body: schedules }),
    })

  it('answer, and are not scheduled', async () => {
    agents([])
    const { client } = open(<AgentsPage />)
    expect(
      await screen.findByRole('link', { name: 'Planifier, réservé aux abonnés' }),
    ).toHaveAttribute('href', '/tarifs')
    expect(screen.queryByRole('button', { name: 'Planifier' })).toBeNull()
    expect(plans(lock('Planifier une question'))).toHaveAttribute('href', '/tarifs')
    expect(screen.queryByRole('button', { name: 'Nouvelle planification' })).toBeNull()
    await waitFor(() => expect(client.isFetching()).toBe(0))
    expect(screen.queryByText(/Rien de planifié|aucune planification/i)).toBeNull()
  })

  it('keep a schedule that was set, to pause it, not to start it again', async () => {
    agents([SCHEDULE, { ...SCHEDULE, id: 'sc2', active: true }])
    open(<AgentsPage />)
    expect(await screen.findByRole('button', { name: 'Mettre en pause' })).toBeEnabled()
    expect(screen.queryByRole('button', { name: 'Reprendre' })).toBeNull()
  })
})

describe('the alerts of a free account', () => {
  it('are the plain ones, the veille under a padlock', async () => {
    stubApi({
      'GET /api/v1/me/searches': () => ({
        body: [
          {
            id: 's1',
            name: 'Nancy',
            query: 'city=Nancy',
            watch: false,
            alert_new: true,
            alert_price_drop: false,
            alert_email: false,
            watch_every_h: 24,
            created_at: 1,
          },
        ],
      }),
    })
    open(<NotificationsPage />)
    expect(await screen.findByLabelText('Nouvelles annonces pour « Nancy »')).toBeEnabled()
    expect(screen.queryByLabelText('Veille IA pour « Nancy »')).toBeNull()
    expect(screen.getByRole('link', { name: 'Veille IA, réservé aux abonnés' })).toHaveAttribute(
      'href',
      '/tarifs',
    )
  })

  it('are chosen when the search is saved', async () => {
    let saved: unknown = null
    stubApi({
      'POST /api/v1/me/searches': async (_u, req) => {
        saved = await req.json()
        return { status: 201, body: { id: 's1' } }
      },
    })
    open(<SaveSearchDialog query="city=Nancy" suggestedName="Nancy" onClose={() => {}} />)
    const dialog = within(screen.getByRole('dialog'))
    expect(dialog.queryByRole('checkbox', { name: 'Veille IA' })).toBeNull()
    expect(dialog.getByRole('link', { name: 'Veille IA, réservé aux abonnés' })).toBeVisible()
    expect(dialog.getAllByText(/^La recherche est relancée sur leboncoin/)).toHaveLength(1)
    expect(dialog.queryByLabelText('Fréquence')).toBeNull()
    const news = dialog.getByRole('checkbox', { name: 'Nouveautés' })
    expect(news).toBeChecked()
    await userEvent.click(dialog.getByRole('checkbox', { name: 'Baisses de prix' }))
    await userEvent.click(dialog.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() =>
      expect(saved).toMatchObject({ watch: false, alert_new: true, alert_price_drop: false }),
    )
  })
})

it('a subscriber reads what the veille does before ticking it', () => {
  stubApi()
  open(<SaveSearchDialog query="city=Nancy" suggestedName="Nancy" onClose={() => {}} />, ME)
  expect(screen.getByRole('checkbox', { name: 'Veille IA' })).not.toBeChecked()
  expect(screen.getAllByText(/^La recherche est relancée sur leboncoin/)).toHaveLength(1)
})

describe('the questions of a free account', () => {
  const CHAT = {
    id: 'c'.repeat(32),
    title: 'Budget',
    model: null,
    council_model: null,
    agent_id: null,
    pending: false,
    created_at: 1,
    updated_at: 1,
  }
  const FIELD = 'Votre message'
  const chat = (asked: () => number, extra = {}) =>
    stubApi({
      'GET /api/v1/me/month': () => ({ body: freeMonth(asked()) }),
      'GET /api/v1/assistant/models': () => ({ body: { models: [], problems: [] } }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: { chat: CHAT, messages: [makeMessage(1, { content: 'Bonjour' })] },
      }),
      ...extra,
    })
  const at = { path: `/chat/${CHAT.id}`, route: '/chat/:id' }

  it.each([
    [0, 'Il vous reste 3 questions offertes.'],
    [2, 'Il vous reste 1 question offerte.'],
  ])('are counted down above the message box (%d asked)', async (asked, said) => {
    chat(() => asked)
    open(<ChatPage />, FREE_ME, at)
    expect(await screen.findByText(said)).toBeVisible()
    expect(screen.getByLabelText(FIELD)).toBeVisible()
  })

  it('leave the message box until the last answer is there, then a padlock', async () => {
    let asked = 2
    const hold = holdReplies()
    chat(() => asked, {
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async () => {
        asked = 3
        await hold.reply(null)()
        return { sse: [['done', { text: 'Voilà.' }]] }
      },
    })
    const { client } = open(<ChatPage />, FREE_ME, at)
    await screen.findByText('Il vous reste 1 question offerte.')
    await userEvent.type(screen.getByLabelText(FIELD), 'Mon budget ?{Enter}')
    await client.invalidateQueries({ queryKey: ['me', 'month'] })
    expect(await screen.findByRole('button', { name: 'Arrêter la réponse' })).toBeVisible()
    expect(screen.queryByText(/questions? offertes?\./)).toBeNull()
    hold.release()
    const locked = await screen.findByRole('region', {
      name: 'Vos questions offertes sont utilisées',
    })
    expect(plans(locked)).toHaveAttribute('href', '/tarifs')
    expect(screen.queryByLabelText(FIELD)).toBeNull()
    expect(screen.getByText('Bonjour')).toBeVisible()
  })

  it('of a subscriber come back on the first of the month', async () => {
    const month = { ...MONTH, questions: 30, resets_at: Date.UTC(2027, 2, 1) / 1000 }
    chat(() => 0, { 'GET /api/v1/me/month': () => ({ body: month }) })
    open(<ChatPage />, ME, at)
    expect(
      await screen.findByText(
        'Vos 30 questions du mois sont utilisées. L’assistant repart le 1 mars.',
      ),
    ).toBeVisible()
    expect(screen.queryByLabelText(FIELD)).toBeNull()
    expect(screen.queryByRole('link', { name: /^Voir l’abonnement/ })).toBeNull()
  })

  it('are not counted on the page of a subscriber who has some left, nor without a limit', async () => {
    let month = { ...MONTH, questions: 12 }
    chat(() => 0, { 'GET /api/v1/me/month': () => ({ body: month }) })
    const { client } = open(<ChatPage />, ME, at)
    expect(await screen.findByLabelText(FIELD)).toBeVisible()
    month = { ...MONTH, questions: 400, limit_questions: 0 }
    await client.invalidateQueries({ queryKey: ['me', 'month'] })
    expect(screen.getByLabelText(FIELD)).toBeVisible()
    expect(screen.queryByText(/Il vous reste/)).toBeNull()
  })

  it('join no document: « + » says what it takes', async () => {
    const spy = chat(() => 0)
    open(<ChatPage />, FREE_ME, at)
    await userEvent.click(await screen.findByRole('button', { name: 'Joindre un document' }))
    expect(plans(lock('Joindre un document'))).toHaveAttribute('href', '/tarifs')
    expect(sent(spy)).not.toContain('GET /api/v1/documents')
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('region', { name: 'Joindre un document' })).toBeNull()
  })

  it('are asked from the home page too, until none is left', async () => {
    let asked = 1
    stubApi({ 'GET /api/v1/me/month': () => ({ body: freeMonth(asked) }) })
    const { client } = open(<HomePage me={FREE_ME} />)
    expect(await screen.findByText('Il vous reste 2 questions offertes.')).toBeVisible()
    expect(screen.getByLabelText('Votre question')).toBeVisible()
    expect(screen.getByRole('button', { name: 'Estimer mon budget' })).toBeVisible()
    asked = 3
    await client.invalidateQueries({ queryKey: ['me', 'month'] })
    expect(
      await screen.findByRole('region', { name: 'Vos questions offertes sont utilisées' }),
    ).toBeVisible()
    expect(screen.queryByLabelText('Votre question')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Estimer mon budget' })).toBeNull()
    expect(screen.getByRole('link', { name: 'Trouver un bien' })).toBeVisible()
  })
})
