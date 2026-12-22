import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { Notification, SavedSearch } from '../../api/client'
import { holdReplies, renderPage, sent, stubApi } from '../../test/utils'
import { NotificationsPage } from './NotificationsPage'

const note = (id: number, extra: Partial<Notification> = {}): Notification => ({
  id,
  kind: 'new_listing',
  listing_id: `ad${id}`,
  title: `Annonce ${id}`,
  detail: '150 000 € · Nancy',
  search_id: 's1',
  search_name: 'Nancy',
  created_at: 1_700_000_000 + id,
  read: false,
  ...extra,
})
const SEARCH: SavedSearch = {
  id: 's1',
  name: 'Nancy',
  query: 'city=Nancy',
  created_at: 1,
  alert_new: true,
  alert_price_drop: false,
  alert_email: false,
  watch: false,
  watch_every_h: 24,
}

describe('NotificationsPage', () => {
  it('lists notifications, filters unread, marks one and then all as read', async () => {
    let items = [
      note(2, { kind: 'price_drop', detail: '−10 % : 200 000 € → 180 000 €' }),
      note(1),
      note(0, { read: true }),
    ]
    const reply = () => ({ body: { unread: items.filter((n) => !n.read).length, items } })
    const spy = stubApi({
      'GET /api/v1/notifications': reply,
      'POST /api/v1/notifications/read': async (_u, req) => {
        const body = (await req.json()) as { ids?: number[] }
        items = items.map((n) => (!body.ids || body.ids.includes(n.id) ? { ...n, read: true } : n))
        return reply()
      },
    })
    renderPage(<NotificationsPage />)
    const list = await screen.findByRole('list', { name: 'Notifications' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    expect(within(list).getByText(/Baisse de prix · Nancy/)).toBeInTheDocument()
    expect(within(list).getByText('−10 % : 200 000 € → 180 000 €')).toBeInTheDocument()
    expect(screen.queryByText('Aucune notification pour l’instant.')).not.toBeInTheDocument()
    const filter = screen.getByRole('group', { name: 'Filtre' })
    const all = within(filter).getByRole('button', { name: 'Toutes' })
    const unread = within(filter).getByRole('button', { name: 'Non lues (2)' })
    expect(within(filter).getAllByRole('button')).toHaveLength(2)
    expect(all).toHaveAttribute('aria-pressed', 'true')
    expect(unread).toHaveAttribute('aria-pressed', 'false')
    await userEvent.click(unread)
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(all).toHaveAttribute('aria-pressed', 'false')
    expect(unread).toHaveAttribute('aria-pressed', 'true')
    await userEvent.click(all)
    expect(within(list).getAllByRole('listitem')).toHaveLength(3)
    await userEvent.click(unread)
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)

    await userEvent.click(screen.getByRole('link', { name: 'Annonce 1' }))
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Non lues (1)' })).toBeInTheDocument(),
    )
    await userEvent.click(screen.getByRole('button', { name: 'Tout marquer comme lu' }))
    expect(await screen.findByText('Rien de non lu.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Tout marquer comme lu' })).toBeDisabled()
    expect(sent(spy).filter((r) => r === 'POST /api/v1/notifications/read')).toHaveLength(2)
  })

  it('names a removed favourite', async () => {
    stubApi({
      'GET /api/v1/notifications': () => ({
        body: {
          unread: 1,
          items: [
            note(1, {
              kind: 'gone',
              search_id: null,
              search_name: 'Favoris',
              detail: 'Retirée après 34 jours en ligne · Annecy',
            }),
          ],
        },
      }),
    })
    renderPage(<NotificationsPage />)
    const list = await screen.findByRole('list', { name: 'Notifications' })
    expect(within(list).getByText(/Annonce retirée · Favoris/)).toBeInTheDocument()
    expect(within(list).getByText('Retirée après 34 jours en ligne · Annecy')).toBeInTheDocument()
  })

  it('turns the favourites’ e-mail on, with no search saved', async () => {
    let settings = { favorites_email: false }
    stubApi({
      'GET /api/v1/me/alerts': () => ({ body: settings }),
      'PUT /api/v1/me/alerts': async (_u, req) => {
        settings = (await req.json()) as typeof settings
        return { body: settings }
      },
    })
    renderPage(<NotificationsPage />)
    const email = await screen.findByLabelText('Par e-mail pour vos favoris')
    await waitFor(() => expect(email).toBeEnabled())
    expect(email).not.toBeChecked()
    expect(screen.getByText('Baisses de prix et annonces retirées')).toBeInTheDocument()
    expect(screen.getByText(/^Sauvegardez une recherche/)).toBeInTheDocument()
    await userEvent.click(email)
    await waitFor(() => expect(email).toBeChecked())
    expect(settings).toEqual({ favorites_email: true })
  })

  it('leaves the favourites’ switch off limits until its state is known', async () => {
    stubApi({ 'GET /api/v1/me/alerts': () => ({ status: 500, body: {} }) })
    renderPage(<NotificationsPage />)
    const email = await screen.findByLabelText('Par e-mail pour vos favoris')
    expect(email).toBeDisabled()
    expect(email).not.toBeChecked()
  })

  it('switches a saved search’s alerts', async () => {
    const query = 'city=Nancy&q=avec%20terrasse&q=garage+double'
    let search = { ...SEARCH, query }
    let patched: unknown = null
    stubApi({
      'GET /api/v1/me/searches': () => ({ body: [search] }),
      'PATCH /api/v1/me/searches/s1': async (_u, req) => {
        patched = await req.json()
        search = { ...search, ...(patched as object) }
        return { body: search }
      },
    })
    renderPage(<NotificationsPage />)
    expect(await screen.findByText('Aucune notification pour l’instant.')).toBeInTheDocument()
    const drop = await screen.findByLabelText('Baisses de prix pour « Nancy »')
    expect(screen.getByRole('link', { name: 'Nancy' })).toHaveAttribute(
      'href',
      `/annonces?${query}`,
    )
    expect(screen.queryByText(/^Sauvegardez une recherche/)).not.toBeInTheDocument()
    expect(drop).not.toBeChecked()
    await userEvent.click(drop)
    await waitFor(() => expect(drop).toBeChecked())
    expect(patched).toEqual({ alert_price_drop: true })
    // No e-mail without something to watch.
    await userEvent.click(screen.getByLabelText('Nouvelles annonces pour « Nancy »'))
    await userEvent.click(screen.getByLabelText('Baisses de prix pour « Nancy »'))
    await waitFor(() => expect(screen.getByLabelText('Par e-mail pour « Nancy »')).toBeDisabled())
    expect(screen.getByLabelText('Veille IA pour « Nancy »')).toBeDisabled()
  })

  it('shows the AI picks and switches a search’s veille and its rhythm', async () => {
    let search: SavedSearch = { ...SEARCH, alert_price_drop: true }
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/notifications': () => ({
        body: {
          unread: 1,
          items: [note(1, { kind: 'ai_pick', detail: '20 % sous le marché, sans risque.' })],
        },
      }),
      'GET /api/v1/me/searches': () => ({ body: [search] }),
      'PATCH /api/v1/me/searches/s1': async (_u, req) => {
        const patch = (await req.json()) as Partial<SavedSearch>
        bodies.push(patch)
        search = { ...search, ...patch }
        return { body: search }
      },
    })
    renderPage(<NotificationsPage />)
    const list = await screen.findByRole('list', { name: 'Notifications' })
    expect(within(list).getByText(/^Sélection IA · Nancy/)).toBeInTheDocument()
    expect(within(list).getByText('20 % sous le marché, sans risque.')).toBeInTheDocument()
    expect(screen.queryByLabelText('Fréquence de la veille de « Nancy »')).not.toBeInTheDocument()
    await userEvent.click(screen.getByLabelText('Veille IA pour « Nancy »'))
    const every = await screen.findByLabelText('Fréquence de la veille de « Nancy »')
    expect(every).toHaveValue('24')
    await userEvent.selectOptions(every, '3')
    await waitFor(() => expect(every).toHaveValue('3'))
    expect(bodies).toEqual([{ watch: true }, { watch_every_h: 3 }])
  })

  it('draws placeholders for the notifications and the alerts while they load', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/notifications': hold.reply({ unread: 0, items: [] }),
      'GET /api/v1/me/searches': hold.reply([SEARCH]),
    })
    renderPage(<NotificationsPage />)
    const notes = screen.getByRole('status', { name: 'Chargement des notifications…' })
    expect(notes).toHaveAttribute('aria-busy', 'true')
    // Three notifications of three lines and an icon, two alerts of a name and three switches.
    expect(notes.children).toHaveLength(3)
    expect(notes.querySelectorAll('[aria-hidden]')).toHaveLength(3 * 4)
    const alerts = screen.getByRole('status', { name: 'Chargement de vos alertes…' })
    expect(alerts.children).toHaveLength(2)
    expect(alerts.querySelectorAll('[aria-hidden]')).toHaveLength(2 * 4)
    expect(screen.queryByText('Aucune notification pour l’instant.')).not.toBeInTheDocument()
    expect(screen.queryByText(/Sauvegardez une recherche/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByText('Aucune notification pour l’instant.')).toBeInTheDocument()
    expect(screen.getByLabelText('Baisses de prix pour « Nancy »')).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: /^Chargement/ })).not.toBeInTheDocument()
  })

  it('points to the explorer when nothing is saved', async () => {
    stubApi({ 'GET /api/v1/notifications': () => ({ status: 500, body: {} }) })
    renderPage(<NotificationsPage />)
    expect(await screen.findByRole('alert')).toHaveTextContent('ne se chargent pas')
    const explorer = screen.getByRole('link', { name: 'les annonces' })
    expect(explorer).toHaveAttribute('href', '/annonces')
    expect(explorer.parentElement!.textContent).toBe(
      'Sauvegardez une recherche depuis les annonces pour être prévenu de ses nouveautés.',
    )
  })
})
