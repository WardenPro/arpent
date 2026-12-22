import { QueryClient } from '@tanstack/react-query'
import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { ActionBlock, AlertState } from '../../api/chats'
import type { SavedListing, SavedSearch } from '../../api/client'
import { holdReplies, ME, renderPage, sent, stubApi } from '../../test/utils'
import { ActionBlockView } from './ActionBlockView'

const LISTING: SavedListing = {
  id: 'ad1',
  title: 'T3 vue mer',
  price: 310000,
  kind: 'for_sale',
  image: null,
  city: 'La Ciotat',
}
const OFF: AlertState = { alert_new: false, alert_price_drop: false, alert_email: false }
const ON: AlertState = { alert_new: true, alert_price_drop: true, alert_email: false }
const SEARCH = { id: 'a1', name: 'La Ciotat', query: 'city=La+Ciotat&q=vue+mer' }
const ROW: SavedSearch = {
  ...SEARCH,
  ...ON,
  watch: false,
  watch_every_h: 24,
  watched_at: null,
  created_at: 1,
}

/** An account the routes really change, as the server would. */
function account({
  favorites = [],
  searches = [],
}: { favorites?: SavedListing[]; searches?: SavedSearch[] } = {}) {
  const state = { favorites, searches, bodies: [] as unknown[] }
  const spy = stubApi({
    'GET /api/v1/me/favorites': () => ({ body: state.favorites }),
    'PUT /api/v1/me/favorites/ad1': async (_u, req) => {
      state.favorites = [(await req.json()) as SavedListing]
      return { status: 204 }
    },
    'DELETE /api/v1/me/favorites/ad1': () => {
      state.favorites = []
      return { status: 204 }
    },
    'PATCH /api/v1/me/favorites/ad1': async (_u, req) => {
      const row = { ...state.favorites[0], ...((await req.json()) as object) } as SavedListing
      state.favorites = [row]
      return { body: row }
    },
    'GET /api/v1/me/searches': () => ({ body: state.searches }),
    'POST /api/v1/me/searches': async (_u, req) => {
      const body = (await req.json()) as SavedSearch
      state.bodies.push(body)
      const row = { ...ROW, ...body, id: 'new1' }
      state.searches = [row]
      return { status: 201, body: row }
    },
    'PATCH /api/v1/me/searches/a1': async (_u, req) => {
      const body = (await req.json()) as AlertState
      state.bodies.push(body)
      state.searches = state.searches.map((s) => ({ ...s, ...body }))
      return { body: state.searches[0] }
    },
    'DELETE /api/v1/me/searches/a1': () => {
      state.searches = []
      return { status: 204 }
    },
  })
  return { state, spy }
}

const show = (block: ActionBlock) => renderPage(<ActionBlockView block={block} />)
const title = () => screen.getByRole('status')
/** The tick beside the title: what it says is in place, not a question. */
const ticked = () => title().querySelector('svg') !== null
const button = (name: string) => screen.getByRole('button', { name })
const click = async (name: string) => {
  await waitFor(() => expect(button(name)).toBeEnabled())
  await userEvent.click(button(name))
}

describe('a favourite', () => {
  const added: ActionBlock = {
    type: 'action',
    action: 'add_favorite',
    done: true,
    listing: LISTING,
  }

  it('says what was added, links to the ad, and « Annuler » removes it', async () => {
    const { state, spy } = account({ favorites: [LISTING] })
    show(added)
    const card = screen.getByRole('group', { name: 'Action : T3 vue mer' })
    // Before the account is read: what the block says, and nothing to press yet.
    expect(title()).toHaveTextContent('Ajoutée à vos favoris')
    expect(ticked()).toBe(true)
    expect(screen.queryByRole('alert')).toBeNull()
    expect(button('Annuler')).toBeDisabled()
    expect(within(card).getByText(/^310\s000\s€ · La Ciotat$/)).toBeInTheDocument()
    expect(within(card).getByRole('link', { name: 'Voir l’annonce' })).toHaveAttribute(
      'href',
      '/annonces/ad1',
    )
    await click('Annuler')
    await waitFor(() => expect(title()).toHaveTextContent('Cette annonce n’est plus dans vos'))
    expect(sent(spy)).toContain('DELETE /api/v1/me/favorites/ad1')
    expect(state.favorites).toEqual([])
    expect(ticked()).toBe(false)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('other favourites are not this one', async () => {
    account({ favorites: [{ ...LISTING, id: 'other' }] })
    show(added)
    await waitFor(() => expect(title()).toHaveTextContent('Cette annonce n’est plus dans vos'))
  })

  it('taken away elsewhere, « Annuler » keeps it again and writes nothing on it', async () => {
    const { state, spy } = account()
    show({ type: 'action', action: 'remove_favorite', done: false, listing: LISTING })
    await click('Annuler')
    await waitFor(() => expect(state.favorites).toEqual([LISTING]))
    await waitFor(() => expect(title()).toHaveTextContent('Retirer cette annonce de vos favoris ?'))
    expect(sent(spy)).not.toContain('PATCH /api/v1/me/favorites/ad1')
  })

  it('removed elsewhere since: the card says so, whatever the block says', async () => {
    account()
    show(added)
    await waitFor(() => expect(title()).toHaveTextContent('Cette annonce n’est plus dans vos'))
  })

  it('only proposed, it is added by the person', async () => {
    const { state } = account()
    show({ ...added, done: false })
    expect(title()).toHaveTextContent('Ajouter cette annonce à vos favoris ?')
    expect(ticked()).toBe(false)
    await click('Ajouter')
    await waitFor(() => expect(title()).toHaveTextContent('Ajoutée à vos favoris'))
    expect(state.favorites).toEqual([LISTING])
  })

  it('is removed only once confirmed, and comes back as it was', async () => {
    const { state } = account({ favorites: [LISTING] })
    show({ type: 'action', action: 'remove_favorite', done: false, listing: LISTING })
    expect(title()).toHaveTextContent('Retirer cette annonce de vos favoris ?')
    expect(state.favorites).toEqual([LISTING])
    await click('Retirer')
    await waitFor(() => expect(title()).toHaveTextContent('Retirée de vos favoris'))
    expect(ticked()).toBe(true)
    expect(state.favorites).toEqual([])
    await click('Annuler')
    await waitFor(() => expect(title()).toHaveTextContent('Retirer cette annonce de vos favoris ?'))
    expect(state.favorites).toEqual([LISTING])
  })

  // What the person wrote on their favourites page (« Suivi »), and the price of that day.
  const TRACKING = { stage: 'visit', note: 'Rappeler', visit_at: 1_800_000_000, offer_amount: null }
  const TRACKED = { ...LISTING, price: 330_000, ...TRACKING } as SavedListing

  it('removing one written on says what goes with it, and « Annuler » brings it all back', async () => {
    const { state } = account({ favorites: [TRACKED] })
    show({ type: 'action', action: 'remove_favorite', done: false, listing: LISTING })
    expect(
      await screen.findByText(/^Votre suivi de ce bien \(note, date de visite, offre\) sera/),
    ).toBeInTheDocument()
    await click('Retirer')
    await waitFor(() => expect(title()).toHaveTextContent('Retirée de vos favoris'))
    expect(state.favorites).toEqual([])
    await click('Annuler')
    await waitFor(() => expect(state.favorites).toEqual([TRACKED]))
    expect(title()).toHaveTextContent('Retirer cette annonce de vos favoris ?')
  })

  it('shows the price of today, before and after it is taken away', async () => {
    account({ favorites: [{ ...LISTING, price_now: 295_000 } as SavedListing] })
    show({ type: 'action', action: 'remove_favorite', done: false, listing: LISTING })
    expect(await screen.findByText(/^295\s000\s€ · La Ciotat$/)).toBeInTheDocument()
    await click('Retirer')
    await waitFor(() => expect(title()).toHaveTextContent('Retirée de vos favoris'))
    expect(screen.getByText(/^295\s000\s€ · La Ciotat$/)).toBeInTheDocument()
  })

  it('nothing written on it: nothing is said to be lost', async () => {
    account({ favorites: [LISTING] })
    show({ type: 'action', action: 'remove_favorite', done: false, listing: LISTING })
    await waitFor(() => expect(button('Retirer')).toBeEnabled())
    expect(screen.queryByText(/Votre suivi/)).toBeNull()
  })

  it('added here and written on since: undoing would lose that, so it is not offered', async () => {
    account({ favorites: [TRACKED] })
    show(added)
    await waitFor(() => expect(title()).toHaveTextContent('Ajoutée à vos favoris, suivie depuis'))
    expect(ticked()).toBe(true)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('an ad with neither title, price nor town still has a card', () => {
    account()
    show({ ...added, listing: { ...LISTING, title: null, price: null, city: null } })
    const card = screen.getByRole('group', { name: 'Action : Annonce' })
    // The price alone: no « · » left hanging for the town.
    expect(within(card).getByText('Prix non communiqué')).toBeInTheDocument()
  })

  it('a refusal is said, and nothing pretends to have changed', async () => {
    account({ favorites: [LISTING] })
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [LISTING] }),
      'DELETE /api/v1/me/favorites/ad1': () => ({ status: 500, body: { detail: 'non' } }),
    })
    show(added)
    await click('Annuler')
    expect(await screen.findByRole('alert')).toHaveTextContent('Rien n’a changé : favori refusé')
    expect(title()).toHaveTextContent('Ajoutée à vos favoris')
  })

  it('an account that cannot be read leaves the button off and says why', async () => {
    stubApi({ 'GET /api/v1/me/favorites': () => ({ status: 500, body: { detail: 'non' } }) })
    show(added)
    expect(await screen.findByRole('alert')).toHaveTextContent('n’a pas pu être relu')
    expect(button('Annuler')).toBeDisabled()
  })

  it('does not trust what was read before the action', async () => {
    const reply = holdReplies()
    stubApi({ 'GET /api/v1/me/favorites': reply.reply([LISTING]) })
    const client = new QueryClient({
      defaultOptions: { queries: { retry: false, staleTime: 60_000 } },
    })
    client.setQueryData(['me'], ME)
    client.setQueryData(['me', 'favorites'], [])
    renderPage(<ActionBlockView block={added} />, { client })
    expect(title()).toHaveTextContent('Ajoutée à vos favoris')
    expect(button('Annuler')).toBeDisabled()
    reply.release()
    await waitFor(() => expect(button('Annuler')).toBeEnabled())
  })
})

describe('a saved search', () => {
  const saved: ActionBlock = {
    type: 'action',
    action: 'save_search',
    done: true,
    search: SEARCH,
    after: ON,
  }

  it('says what is watched and how, links to it, and « Annuler » deletes it', async () => {
    const { state } = account({ searches: [ROW] })
    show(saved)
    const card = screen.getByRole('group', { name: 'Action : La Ciotat' })
    expect(title()).toHaveTextContent('Alerte créée')
    expect(ticked()).toBe(true)
    expect(card).toHaveTextContent('Vente · La Ciotat · Vue mer')
    expect(within(card).getByText('Alertes : nouvelles annonces, baisses de prix').tagName).toBe(
      'P',
    )
    expect(screen.getByRole('link', { name: 'Voir la recherche' })).toHaveAttribute(
      'href',
      '/annonces?city=La+Ciotat&q=vue+mer',
    )
    expect(screen.getByRole('link', { name: 'Gérer les alertes' })).toHaveAttribute(
      'href',
      '/notifications',
    )
    await click('Annuler')
    await waitFor(() => expect(title()).toHaveTextContent('n’est plus enregistrée'))
    expect(state.searches).toEqual([])
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('gone since, the others are not this one', async () => {
    account({ searches: [{ ...ROW, id: 'other' }] })
    show(saved)
    await waitFor(() => expect(title()).toHaveTextContent('n’est plus enregistrée'))
  })

  it.each([
    ['its price drops', { alert_price_drop: false }, 'Alertes : nouvelles annonces'],
    ['its alerts', { alert_new: false }, 'Alertes : baisses de prix'],
    ['its veille', { watch: true }, 'Alertes : nouvelles annonces, baisses de prix'],
  ])('set since on another page (%s), it is no longer undone from here', async (_, change, now) => {
    account({ searches: [{ ...ROW, ...change }] })
    show(saved)
    await waitFor(() => expect(title()).toHaveTextContent('Recherche enregistrée, réglée depuis'))
    expect(ticked()).toBe(true)
    expect(screen.getByRole('group')).toHaveTextContent(now)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('only proposed, it is created by the person, without any paid veille', async () => {
    const { state } = account({ searches: [{ ...ROW, id: 'other', query: 'city=Nancy' }] })
    show({
      ...saved,
      done: false,
      search: { ...SEARCH, id: null, query: 'city=La+Ciotat&kind=for_rent' },
      after: { ...ON, alert_email: true },
    })
    expect(title()).toHaveTextContent('Créer cette alerte ?')
    expect(screen.getByRole('group')).toHaveTextContent('Location · La Ciotat')
    await click('Créer l’alerte')
    await waitFor(() => expect(title()).toHaveTextContent('Alerte créée'))
    expect(screen.getByRole('group')).toHaveTextContent('baisses de prix, par e-mail aussi')
    expect(state.bodies).toEqual([
      {
        name: 'La Ciotat',
        query: 'city=La+Ciotat&kind=for_rent',
        alert_new: true,
        alert_price_drop: true,
        alert_email: true,
        watch: false,
        watch_every_h: 24,
      },
    ])
  })

  it('without alert, it does not speak of one', async () => {
    account()
    show({ ...saved, done: false, search: { ...SEARCH, id: null }, after: OFF })
    expect(title()).toHaveTextContent('Enregistrer cette recherche ?')
    expect(screen.getByRole('group')).toHaveTextContent('Sans alerte')
    await click('Enregistrer')
    await waitFor(() => expect(title()).toHaveTextContent('Recherche enregistrée'))
  })
})

describe('the alerts of a search', () => {
  const cut: ActionBlock = {
    type: 'action',
    action: 'set_alerts',
    done: false,
    search: SEARCH,
    before: ON,
    after: OFF,
  }

  it('are switched off only once confirmed, and switched back on as they were', async () => {
    const { state } = account({ searches: [ROW] })
    show(cut)
    expect(title()).toHaveTextContent('Couper ces alertes ?')
    expect(screen.getByRole('group')).toHaveTextContent(
      'Aujourd’hui : nouvelles annonces, baisses de prix · ensuite : aucune alerte',
    )
    await click('Couper')
    await waitFor(() => expect(title()).toHaveTextContent('Alertes coupées'))
    expect(ticked()).toBe(true)
    await click('Annuler')
    await waitFor(() => expect(title()).toHaveTextContent('Couper ces alertes ?'))
    expect(state.bodies).toEqual([OFF, ON])
  })

  it('one of them only: the question says what stays', async () => {
    account({ searches: [ROW] })
    show({ ...cut, after: { ...ON, alert_new: false } })
    expect(title()).toHaveTextContent('Changer ces alertes ?')
    expect(screen.getByRole('group')).toHaveTextContent('ensuite : baisses de prix')
    await click('Changer')
    await waitFor(() => expect(title()).toHaveTextContent('Alertes réglées'))
  })

  it('switched on when asked, « Annuler » puts them back', async () => {
    const { state } = account({ searches: [ROW] })
    show({ ...cut, done: true, before: OFF, after: ON })
    expect(title()).toHaveTextContent('Alertes réglées')
    await click('Annuler')
    await waitFor(() => expect(title()).toHaveTextContent('Alertes remises comme avant'))
    expect(state.bodies).toEqual([OFF])
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('changed since, or gone: the card says so and offers nothing', async () => {
    const { state } = account({ searches: [{ ...ROW, alert_email: true }] })
    const { unmount } = show(cut)
    await waitFor(() => expect(title()).toHaveTextContent('Alertes modifiées depuis'))
    expect(screen.queryByRole('button')).toBeNull()
    unmount()
    state.searches = [{ ...ROW, id: 'other' }]
    show(cut)
    await waitFor(() => expect(title()).toHaveTextContent('n’est plus enregistrée'))
    expect(screen.queryByRole('button')).toBeNull()
  })
})
