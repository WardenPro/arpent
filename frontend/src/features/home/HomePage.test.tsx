import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import {
  holdReplies,
  makeAgent,
  makeCard,
  makePage,
  ME,
  renderPage,
  sent,
  stubApi,
} from '../../test/utils'
import { HomePage } from './HomePage'

const NEWS = {
  id: 1,
  kind: 'price_drop',
  listing_id: 'ad1',
  title: 'Maison à saisir',
  detail: '−10 % : 200 000 € → 180 000 € · Nancy',
  search_id: 's1',
  search_name: 'Nancy',
  created_at: 1,
  read: false,
}

const FAVORITE = {
  id: 'fav1',
  title: 'T3 vue mer',
  price: 1400,
  kind: 'for_rent' as const,
  city: 'La Ciotat',
  image: null,
  stage: 'to_review' as const,
  note: '',
}

/** The bell at the top of the page, with its dot when there is news to read. */
const bell = () => screen.getByRole('link', { name: /^Mes alertes/ })

const CHAT = {
  id: 'c'.repeat(32),
  title: 'Budget à Nancy',
  created_at: 1,
  updated_at: 1_765_000_000,
}

const SEARCH = {
  id: 's1',
  name: 'Vue mer',
  query: 'city=La+Ciotat&price_max=300000&vue=carte',
  created_at: 1,
  alert_new: false,
  alert_price_drop: false,
}
const search = (n: number, extra = {}) => ({ ...SEARCH, id: `s${n}`, name: `Zone ${n}`, ...extra })
const region = (name: string) => screen.getByRole('region', { name })

describe('HomePage', () => {
  it('shows the latest news beside the greeting, and no shortcut to the agents', async () => {
    stubApi({
      'GET /api/v1/notifications': () => ({ body: { unread: 1, items: [NEWS] } }),
      'GET /api/v1/agents': () => ({ body: [makeAgent('a1', { name: 'Le Conseiller budget' })] }),
    })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByRole('link', { name: /Maison à saisir/ })).toHaveAttribute(
      'href',
      '/annonces/ad1',
    )
    const news = within(region('Nouveautés'))
    expect(news.getByText('−10 % : 200 000 € → 180 000 €')).toBeInTheDocument()
    expect(news.getByRole('link', { name: '1 non lue' })).toHaveAttribute('href', '/notifications')
    // The picker of the question box still offers the agent.
    expect(await screen.findByRole('option', { name: 'Le Conseiller budget' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'Agents' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: /Le Conseiller budget/ })).not.toBeInTheDocument()
  })

  it('greets by first name and counts the unread news', async () => {
    stubApi({
      'GET /api/v1/notifications': () => ({
        body: { unread: 3, items: [{ ...NEWS, title: '' }] },
      }),
    })
    renderPage(<HomePage me={{ ...ME, name: '  camille Dupont' }} />)
    expect(screen.getByRole('heading', { name: 'Bonjour camille' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Voir mon compte' })).toHaveTextContent(/^C$/)
    // An untitled ad still gets a name.
    expect(await screen.findByRole('link', { name: /^Annonce/ })).toHaveAttribute(
      'href',
      '/annonces/ad1',
    )
    expect(screen.getByRole('link', { name: '3 non lues' })).toBeInTheDocument()
    expect(bell()).toHaveAccessibleName('Mes alertes (3 non lues)')
    expect(bell().querySelector('span')).toBeInTheDocument()
  })

  it('keeps the latest news once read, without a count', async () => {
    stubApi({ 'GET /api/v1/notifications': () => ({ body: { unread: 0, items: [NEWS] } }) })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByRole('link', { name: 'Tout voir' })).toHaveAttribute(
      'href',
      '/notifications',
    )
  })

  it('greets by email without a name, and draws no news when there is none', async () => {
    stubApi()
    renderPage(<HomePage me={{ ...ME, name: ' ' }} />)
    expect(screen.getByRole('heading', { name: `Bonjour ${ME.email}` })).toBeInTheDocument()
    expect(await screen.findByText(/Sauvegardez une recherche/)).toHaveTextContent(
      /^Sauvegardez une recherche depuis les annonces : ses biens s’afficheront ici\.$/,
    )
    expect(screen.queryByRole('region', { name: 'Nouveautés' })).not.toBeInTheDocument()
    expect(bell()).toHaveAccessibleName('Mes alertes (0 non lues)')
    expect(bell().querySelector('span')).not.toBeInTheDocument()
  })

  it('sorts the conversations by day', async () => {
    const now = new Date()
    const at = (back: number) =>
      new Date(now.getFullYear(), now.getMonth(), now.getDate() - back, 0, 5).getTime() / 1000
    stubApi({
      'GET /api/v1/chats': () => ({
        body: [
          { ...CHAT, id: 'a', title: 'Du jour', updated_at: at(0), pending: true },
          { ...CHAT, id: 'b', title: 'De la veille', updated_at: at(1) },
          CHAT,
        ],
      }),
    })
    renderPage(<HomePage me={ME} />)
    const today = within(await screen.findByRole('list', { name: 'Aujourd’hui' }))
    expect(today.getByRole('link')).toHaveAccessibleName(/^Réponse en cours\s*Du jour\s*00:05$/)
    const yesterday = within(screen.getByRole('list', { name: 'Hier' }))
    expect(yesterday.getByRole('link')).toHaveAccessibleName(/^De la veille\s*00:05$/)
    const older = within(screen.getByRole('list', { name: 'Plus anciennes' })).getByRole('link')
    expect(older).toHaveAccessibleName(/^Budget à Nancy\s*6 déc. 2025$/)
    expect(older).toHaveAttribute('href', `/chat/${CHAT.id}`)
    expect(screen.queryByRole('list', { name: '7 derniers jours' })).not.toBeInTheDocument()
  })

  it.each([
    [8, 8, 'false'],
    [9, 9, 'true'],
    [31, 30, 'true'],
  ] as const)(
    'shows up to 30 chats and flags long lists (%i chats)',
    async (length, shown, many) => {
      const chats = Array.from({ length }, (_, i) => ({ ...CHAT, id: `c${i}` }))
      stubApi({ 'GET /api/v1/chats': () => ({ body: chats }) })
      renderPage(<HomePage me={ME} />)
      expect(await screen.findAllByRole('link', { name: /Budget à Nancy/ })).toHaveLength(shown)
      expect(region('Conversations')).toHaveAttribute('data-many-chats', many)
    },
  )

  it('previews a saved search: criteria, count, first ads', async () => {
    const spy = stubApi({
      'GET /api/v1/me/searches': () => ({ body: [{ ...SEARCH, alert_new: true }] }),
      'GET /api/v1/listings': () => ({
        body: makePage(
          [
            makeCard('ad1', {
              images: ['https://img.test/1.jpg'],
              market: { decote_pct: 28 } as never,
              is_new: true,
            }),
            makeCard('ad2', {
              kind: 'for_rent',
              price: 1400,
              is_new: true,
              market: { decote_pct: 28 } as never,
            }),
            makeCard('ad3', { price_warning: 'Viager', market: { decote_pct: 40 } as never }),
            makeCard('ad4'),
          ],
          { total: 26 },
        ),
      }),
    })
    renderPage(<HomePage me={ME} />)
    const link = await screen.findByRole('link', { name: 'Voir 26 annonces' })
    const url = '/annonces?city=La+Ciotat&price_max=300000&vue=carte'
    expect(link).toHaveAttribute('href', url)
    const row = within(region('Vos recherches'))
    expect(row.getByRole('button', { name: /^Vue mer/, pressed: true })).toBeInTheDocument()
    expect(row.getByText(/^Vente · La Ciotat · ≤ 300\s000 €$/)).toBeInTheDocument()
    expect(row.getByRole('img', { name: 'Alertes actives' })).toBeInTheDocument()
    // The filters alone are sent, not how the explorer shows them.
    expect(sent(spy)).toContain(
      'GET /api/v1/listings?price_max=300000&city=La%20Ciotat&page=1&page_size=12',
    )

    const [deal, rental, warned, ...others] = row.getAllByRole('article')
    expect(others).toHaveLength(0)
    expect(within(deal!).getByRole('link')).toHaveAttribute('href', '/annonces/ad1')
    expect(deal!.querySelector('img')).toHaveAttribute(
      'src',
      '/api/v1/img?u=https%3A%2F%2Fimg.test%2F1.jpg',
    )
    expect(deal).toHaveTextContent(/250\s000 €4\s000 €\/m²/)
    expect(deal).toHaveTextContent(/m²Opportunité, 28 % sous le marché$/)
    expect(deal).not.toHaveTextContent('Nouvelle annonce')
    expect(within(deal!).getByRole('button', { name: 'Ajouter aux favoris' })).toBeInTheDocument()
    // A rental says neither a sale's price per m² nor its discount.
    expect(rental).toHaveTextContent(/1\s400 € \/mois/)
    expect(rental).not.toHaveTextContent('€/m²')
    expect(within(rental!).getByText(/\/mois$/).nextElementSibling).toBeNull()
    expect(rental).toHaveTextContent('Nouvelle annonce')
    expect(rental!.querySelector('img')).not.toBeInTheDocument()
    // A price that cannot be compared is never called a bargain.
    expect(warned).toHaveTextContent('Viager · prix non comparable')
    expect(warned).not.toHaveTextContent('Opportunité')
    // A bargain and a warning never look alike.
    expect(within(deal!).getByText(/sous le marché$/)).toHaveClass('text-success-fg')
    expect(within(warned!).getByText(/prix non comparable$/)).toHaveClass('text-accent-fg')
    // The whole ad is the link, not its title alone.
    expect(within(deal!).getByRole('link')).toHaveClass('after:inset-0')
    // The fourth waits on the next page.
    const back = row.getByRole('button', { name: 'Vos recherches : précédents' })
    const next = row.getByRole('button', { name: 'Vos recherches : suivants' })
    expect(back).toBeDisabled()
    await userEvent.click(next)
    expect(row.getByRole('article')).toHaveTextContent(/La Ciotat \(13600\)$/)
    expect(within(row.getByRole('article')).getByRole('link')).toHaveAttribute(
      'href',
      '/annonces/ad4',
    )
    expect(next).toBeDisabled()
    await userEvent.click(back)
    expect(row.getAllByRole('article')).toHaveLength(3)
  })

  it('runs one search at a time, from its first page', async () => {
    const ads = (...ids: string[]) => makePage(ids.map((id) => makeCard(id)))
    const spy = stubApi({
      'GET /api/v1/me/searches': () => ({
        body: [
          search(1, { query: 'kind=car' }),
          search(2, { alert_price_drop: true }),
          search(3, { query: 'city=Nancy&kind=for_rent' }),
        ],
      }),
      'GET /api/v1/listings': (url) => ({
        body:
          url.searchParams.get('city') === 'Nancy'
            ? makePage([])
            : url.searchParams.get('kind') === 'car'
              ? ads('c1', 'c2', 'c3', 'c4')
              : ads('v1', 'v2', 'v3', 'v4', 'v5'),
      }),
    })
    const runs = () => sent(spy).filter((r) => r.startsWith('GET /api/v1/listings?')).length
    renderPage(<HomePage me={ME} />)
    expect(await screen.findAllByRole('article')).toHaveLength(3)
    expect(screen.getByText('Voiture')).toBeInTheDocument()
    expect(runs()).toBe(1)
    await userEvent.click(screen.getByRole('button', { name: 'Vos recherches : suivants' }))
    expect(screen.getAllByRole('article')).toHaveLength(1)

    await userEvent.click(screen.getByRole('button', { name: /^Zone 2\s*Alertes actives$/ }))
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(3))
    expect(screen.getByRole('button', { name: /^Zone 2/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Zone 1' })).toHaveAttribute('aria-pressed', 'false')
    expect(runs()).toBe(2)

    await userEvent.click(screen.getByRole('button', { name: 'Zone 3' }))
    expect(await screen.findByText('Aucune annonce pour l’instant.')).toBeInTheDocument()
    expect(screen.getByText(/^Location · /)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ouvrir la recherche' })).toHaveAttribute(
      'href',
      '/annonces?city=Nancy&kind=for_rent',
    )
    expect(screen.queryByRole('button', { name: /suivants$/ })).not.toBeInTheDocument()
  })

  it('draws a favourite with its description', async () => {
    const spy = stubApi({
      'GET /api/v1/me/favorites': () => ({ body: [FAVORITE] }),
      'GET /api/v1/listings/cards': () => ({ body: [makeCard('fav1')] }),
    })
    renderPage(<HomePage me={ME} />)
    const favorites = within(region('Favoris'))
    expect(await favorites.findByText('Bel appartement vue mer.')).toBeInTheDocument()
    const link = within(favorites.getByRole('article')).getByRole('link')
    expect(link).toHaveAttribute('href', '/annonces/fav1')
    // Above it, the way to the page where favourites are followed and compared.
    expect(favorites.getByRole('link', { name: 'Suivre et comparer' })).toHaveAttribute(
      'href',
      '/favoris',
    )
    // Alone, it has room for a longer description, and its whole row is the link.
    expect(favorites.getByText('Bel appartement vue mer.')).toHaveClass('line-clamp-6')
    expect(link).toHaveClass('after:inset-0')
    // Alone, no arrow: the heart is the only button.
    expect(favorites.getByRole('button')).toHaveAccessibleName('Retirer des favoris')
    expect(sent(spy)).toContain('GET /api/v1/listings/cards?ids=fav1')
  })

  it('says how much a favourite moved since it was kept, and when it was read', async () => {
    const at = Date.UTC(2026, 11, 21, 12) / 1000
    stubApi({
      'GET /api/v1/me/favorites': () => ({
        body: [
          { ...FAVORITE, price: 265_000, price_now: 250_000, checked_at: at },
          { ...FAVORITE, id: 'fav2', price: 240_000, price_now: 250_000 },
          // Unmoved, never read, no price that day: nothing to say.
          { ...FAVORITE, id: 'fav3', price: 250_000, price_now: 250_000 },
          { ...FAVORITE, id: 'fav4', price: null, price_now: 250_000 },
          // No longer answered by the server: its last known price, not the old one.
          { ...FAVORITE, id: 'fav5', kind: 'for_sale', price: 200_000, price_now: 190_000 },
        ],
      }),
      'GET /api/v1/listings/cards': () => ({
        body: ['fav1', 'fav2', 'fav3', 'fav4'].map((id) => makeCard(id)),
      }),
    })
    renderPage(<HomePage me={ME} />)
    const favorites = within(region('Favoris'))
    const [down, up] = await favorites.findAllByRole('article')
    const drop = within(down!).getByText(/depuis l’ajout$/)
    expect(drop).toHaveTextContent('−15 000 € (−5,7 %) depuis l’ajout')
    expect(drop).toHaveClass('text-success-fg')
    expect(down).toHaveTextContent('La Ciotat (13600) · prix vérifié le 21 déc.')
    const raise = within(up!).getByText(/depuis l’ajout$/)
    expect(raise).toHaveTextContent('+10 000 € (+4,2 %) depuis l’ajout')
    expect(raise).toHaveClass('text-accent-fg')
    expect(up).not.toHaveTextContent('prix vérifié')

    const next = favorites.getByRole('button', { name: 'Favoris : suivants' })
    await userEvent.click(next)
    expect(favorites.queryByText(/depuis l’ajout/)).not.toBeInTheDocument()
    await userEvent.click(next)
    expect(favorites.getByRole('article')).toHaveTextContent(
      /190\s000 €−10\s000 € \(−5 %\) depuis l’ajout/,
    )
  })

  it('falls back on what was saved for a favourite no longer listed', async () => {
    stubApi({
      'GET /api/v1/me/favorites': () => ({
        body: [
          { ...FAVORITE, image: 'https://img.test/f.jpg' },
          { ...FAVORITE, id: 'fav2', title: null },
          { ...FAVORITE, id: 'fav3' },
        ],
      }),
      'GET /api/v1/listings/cards': () => ({
        body: [makeCard('fav3', { market: { decote_pct: 12 } as never })],
      }),
    })
    renderPage(<HomePage me={ME} />)
    const favorites = within(region('Favoris'))
    const [kept, untitled] = await favorites.findAllByRole('article')
    expect(kept).toHaveTextContent(/1\s400 € \/mois/)
    expect(kept).toHaveTextContent('La CiotatT3 vue mer')
    expect(kept!.querySelector('img')).toHaveAttribute(
      'src',
      '/api/v1/img?u=https%3A%2F%2Fimg.test%2Ff.jpg',
    )
    expect(untitled).toHaveTextContent(/La Ciotat$/)
    expect(untitled!.querySelector('img')).not.toBeInTheDocument()
    await userEvent.click(favorites.getByRole('button', { name: 'Favoris : suivants' }))
    const listed = favorites.getByRole('article')
    expect(listed).toHaveTextContent(
      'La Ciotat (13600)Opportunité, 12 % sous le marchéBel appartement vue mer.',
    )
    expect(within(listed).getByRole('link')).toHaveAttribute('href', '/annonces/fav3')
  })

  it('turns through the favourites two by two, and asks for at most 50 cards', async () => {
    let all = Array.from({ length: 51 }, (_, i) => ({ ...FAVORITE, id: `f${i}` }))
    const asked: string[][] = []
    stubApi({
      'GET /api/v1/me/favorites': () => ({ body: all }),
      'GET /api/v1/listings/cards': (url) => {
        const ids = url.searchParams.getAll('ids')
        asked.push(ids)
        return { body: ids.map((id) => makeCard(id)) }
      },
      'DELETE /api/v1/me/favorites/*': () => {
        all = all.slice(0, 2)
        return { status: 204 }
      },
    })
    renderPage(<HomePage me={ME} />)
    const favorites = within(region('Favoris'))
    expect(await favorites.findAllByRole('article')).toHaveLength(2)
    expect(asked.map((ids) => ids.length)).toEqual([50])
    await userEvent.click(favorites.getByRole('button', { name: 'Favoris : suivants' }))
    const [third] = favorites.getAllByRole('article')
    expect(within(third!).getByRole('link')).toHaveAttribute('href', '/annonces/f2')
    expect(within(third!).getByText('Bel appartement vue mer.')).toHaveClass('line-clamp-3')
    // Fewer favourites than the page looked at: the last page left, never a blank one.
    await userEvent.click(within(third!).getByRole('button', { name: 'Retirer des favoris' }))
    await waitFor(() =>
      expect(favorites.queryByRole('button', { name: /suivants$/ })).not.toBeInTheDocument(),
    )
    expect(favorites.getAllByRole('article')).toHaveLength(2)
    // The cards are asked again for the favourites left.
    await waitFor(() => expect(asked.map((ids) => ids.length)).toEqual([50, 2]))
  })

  it('swipes through every ad on a phone, and goes back to pages on a wide window', async () => {
    let narrow = true
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: narrow && query === '(max-width: 767px)',
    }))
    const ids = ['a', 'b', 'c', 'd', 'e']
    stubApi({
      'GET /api/v1/me/searches': () => ({ body: [SEARCH] }),
      'GET /api/v1/listings': () => ({ body: makePage(ids.map((id) => makeCard(id))) }),
      'GET /api/v1/me/favorites': () => ({ body: ids.map((id) => ({ ...FAVORITE, id })) }),
      'GET /api/v1/listings/cards': () => ({ body: ids.map((id) => makeCard(id)) }),
    })
    renderPage(<HomePage me={ME} />)
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(10))
    const searches = within(region('Vos recherches'))
    const favorites = within(region('Favoris'))
    expect(searches.getAllByRole('article')).toHaveLength(5)
    for (const block of [searches, favorites]) {
      expect(block.getAllByRole('article')[0]!.parentElement).toHaveClass('overflow-x-auto')
    }
    // The favourites keep their description; a search's ads stay short.
    expect(favorites.getAllByText('Bel appartement vue mer.')).toHaveLength(5)
    expect(searches.queryByText('Bel appartement vue mer.')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /suivants$/ })).not.toBeInTheDocument()

    narrow = false
    act(() => void window.dispatchEvent(new Event('resize')))
    expect(searches.getAllByRole('article')).toHaveLength(3)
    expect(favorites.getAllByRole('article')).toHaveLength(2)
    expect(screen.getAllByRole('button', { name: /suivants$/ })).toHaveLength(2)
  })

  it('says what cannot be loaded instead of calling it empty', async () => {
    const boom = () => ({ status: 500, body: { detail: 'boom' } })
    stubApi({
      'GET /api/v1/chats': boom,
      'GET /api/v1/me/favorites': boom,
      'GET /api/v1/me/searches': boom,
    })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByText('Conversations indisponibles.')).toBeInTheDocument()
    expect(await screen.findByText('Favoris indisponibles.')).toBeInTheDocument()
    expect(await screen.findByText('Recherches indisponibles.')).toBeInTheDocument()
  })

  it('keeps a search whose ads cannot be loaded', async () => {
    stubApi({
      'GET /api/v1/me/searches': () => ({ body: [SEARCH] }),
      'GET /api/v1/listings': () => ({ status: 503, body: { detail: 'boom' } }),
    })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByText('Annonces indisponibles.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Ouvrir la recherche' })).toHaveAttribute(
      'href',
      '/annonces?city=La+Ciotat&price_max=300000&vue=carte',
    )
  })

  it('draws a placeholder in each block while it loads', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/chats': hold.reply([CHAT]),
      'GET /api/v1/me/searches': hold.reply([]),
      'GET /api/v1/me/favorites': hold.reply([]),
      'GET /api/v1/agents': hold.reply([]),
    })
    renderPage(<HomePage me={ME} />)
    for (const name of [
      'Chargement des conversations…',
      'Chargement des recherches…',
      'Chargement des favoris…',
    ]) {
      const block = screen.getByRole('status', { name })
      expect(block).toHaveAttribute('aria-busy', 'true')
      expect(block.querySelector('.bg-panel-hover')).not.toBeNull()
    }
    expect(screen.queryByText('Aucune conversation pour l’instant.')).not.toBeInTheDocument()
    expect(screen.queryByText(/Sauvegardez une recherche/)).not.toBeInTheDocument()
    expect(screen.queryByText(/^Aucun favori/)).not.toBeInTheDocument()
    // Until the agents arrive, only the default one or the assistant alone can be picked.
    const picker = screen.getByLabelText('Choisir un agent')
    expect(picker).toHaveValue('')
    expect(
      within(picker)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Agent par défaut', 'Assistant seul, sans spécialistes'])

    hold.release()
    expect(await screen.findByRole('link', { name: /Budget à Nancy/ })).toBeInTheDocument()
    expect(await screen.findByText(/^Aucun favori/)).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: /^Chargement/ })).not.toBeInTheDocument()
  })

  it('draws placeholders while the ads of a search and the favourites load', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/me/searches': () => ({ body: [SEARCH] }),
      'GET /api/v1/me/favorites': () => ({ body: [FAVORITE] }),
      'GET /api/v1/listings': hold.reply(makePage([makeCard('ad1')])),
      'GET /api/v1/listings/cards': hold.reply([makeCard('fav1')]),
    })
    renderPage(<HomePage me={ME} />)
    const ads = 'Chargement des annonces de Vue mer…'
    expect(await screen.findByRole('status', { name: ads })).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Chargement des favoris…' })).toBeInTheDocument()
    expect(screen.queryByRole('article')).not.toBeInTheDocument()
    hold.release()
    await waitFor(() => expect(screen.getAllByRole('article')).toHaveLength(2))
  })

  it('keeps the draft and sends the question to the selected agent', async () => {
    const agent = makeAgent('budget')
    let body: unknown
    stubApi({
      'GET /api/v1/agents': () => ({ body: [agent] }),
      'POST /api/v1/chats': async (_url, req) => {
        body = await req.json()
        return { status: 201, body: CHAT }
      },
    })
    renderPage(<HomePage me={ME} />)
    const user = userEvent.setup()
    await user.selectOptions(
      screen.getByLabelText('Choisir un agent'),
      await screen.findByRole('option', { name: agent.name }),
    )
    const question = screen.getByLabelText('Votre question')
    await user.type(question, 'Mon apport suffit-il ?')
    await user.click(screen.getByRole('button', { name: 'Estimer mon budget' }))
    expect(question).toHaveValue('Mon apport suffit-il ?')
    // The button submits the form, which never reloads the page.
    const submits: boolean[] = []
    const record = (e: Event) => submits.push(e.defaultPrevented)
    window.addEventListener('submit', record)
    await user.click(screen.getByRole('button', { name: 'Demander à l’assistant' }))
    window.removeEventListener('submit', record)
    expect(submits).toEqual([true])
    await waitFor(() => expect(body).toEqual({ agent_id: agent.id }))
  })

  it('offers the general agent first, and the assistant alone last', async () => {
    const general = makeAgent('general', { name: 'L’Agent général', consults: true })
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/agents': () => ({ body: [general, makeAgent('budget')] }),
      'POST /api/v1/chats': async (_url, req) => {
        bodies.push(await req.json())
        return { status: 500, body: {} } // stays on the page, to ask again
      },
    })
    renderPage(<HomePage me={ME} />)
    const user = userEvent.setup()
    const picker = screen.getByLabelText('Choisir un agent')
    await screen.findByRole('option', { name: 'L’Agent général' })
    expect(
      within(picker)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['L’Agent général', 'Agent budget', 'Assistant seul, sans spécialistes'])
    expect(within(picker).getByRole('option', { name: 'L’Agent général' })).toHaveProperty(
      'selected',
      true,
    )
    await user.type(screen.getByLabelText('Votre question'), 'Un T3 ?{Enter}')
    await waitFor(() => expect(bodies).toEqual([{}])) // the server's default: the general agent
    await screen.findByRole('alert')
    await user.selectOptions(picker, 'Assistant seul, sans spécialistes')
    await user.type(screen.getByLabelText('Votre question'), '{Enter}')
    await waitFor(() => expect(bodies).toEqual([{}, { agent_id: null }]))
  })

  it('starts the budget question in an empty box', async () => {
    stubApi()
    renderPage(<HomePage me={ME} />)
    const user = userEvent.setup()
    const question = screen.getByLabelText('Votre question')
    await user.type(question, '  ')
    await user.click(screen.getByRole('button', { name: 'Estimer mon budget' }))
    expect(question).toHaveValue('Quel est mon budget pour acheter avec un revenu mensuel net de ')
    expect(question).toHaveFocus()
  })

  it('sends neither a blank question nor the same one twice', async () => {
    const hold = holdReplies()
    const spy = stubApi({ 'POST /api/v1/chats': hold.reply(CHAT) })
    const posts = () => sent(spy).filter((r) => r === 'POST /api/v1/chats').length
    renderPage(<HomePage me={ME} />)
    const user = userEvent.setup()
    const question = screen.getByLabelText('Votre question')
    const ask = screen.getByRole('button', { name: 'Demander à l’assistant' })
    await user.type(question, '   ')
    expect(ask).toBeDisabled()
    // Enter sends rather than breaking the line, and a blank box sends nothing.
    await user.keyboard('{Enter}')
    expect(question).toHaveValue('   ')
    await act(() => new Promise<void>((resolve) => setTimeout(resolve, 20)))
    expect(posts()).toBe(0)
    await user.type(question, 'Mon budget ?{Enter}')
    expect(question).toHaveValue('   Mon budget ?')
    await waitFor(() => expect(posts()).toBe(1))
    expect(ask).toBeDisabled()
    await user.keyboard('{Enter}')
    expect(posts()).toBe(1)
    hold.release()
  })

  it('opens one conversation for a double click', async () => {
    const hold = holdReplies()
    const spy = stubApi({ 'POST /api/v1/chats': hold.reply(CHAT) })
    renderPage(<HomePage me={ME} />)
    await userEvent.type(screen.getByLabelText('Votre question'), 'Mon budget ?')
    const ask = screen.getByRole('button', { name: 'Demander à l’assistant' })
    // Both clicks land before the button is drawn disabled.
    act(() => {
      ask.click()
      ask.click()
    })
    await waitFor(() => expect(ask).toBeDisabled())
    expect(sent(spy).filter((r) => r === 'POST /api/v1/chats')).toHaveLength(1)
    hold.release()
  })

  it('says when the question could not be sent, and sends it again when asked', async () => {
    const spy = stubApi({
      'POST /api/v1/chats': () => ({ status: 500, body: { detail: 'boom' } }),
    })
    renderPage(<HomePage me={ME} />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Votre question'), 'Mon budget ?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Envoi impossible. Réessayez.')
    await userEvent.click(screen.getByRole('button', { name: 'Demander à l’assistant' }))
    await waitFor(() => expect(sent(spy).filter((r) => r === 'POST /api/v1/chats')).toHaveLength(2))
  })

  it('starts a conversation from the question box', async () => {
    let body: unknown
    const spy = stubApi({
      'GET /api/v1/chats': () => ({ body: [] }),
      'POST /api/v1/chats': async (_url, req) => {
        body = await req.json()
        return { status: 201, body: CHAT }
      },
    })
    renderPage(
      <Routes>
        <Route path="/" element={<HomePage me={ME} />} />
        <Route path="/chat/:id" element={<p>conversation ouverte</p>} />
      </Routes>,
    )
    expect(await screen.findByText('Aucune conversation pour l’instant.')).toBeInTheDocument()
    const ask = screen.getByRole('button', { name: 'Demander à l’assistant' })
    expect(ask).toBeDisabled()
    await userEvent.type(screen.getByLabelText('Votre question'), 'Mon budget ?{Enter}')
    expect(await screen.findByText('conversation ouverte')).toBeInTheDocument()
    await waitFor(() => expect(sent(spy)).toContain('POST /api/v1/chats'))
    // No agent picked: the default one answers.
    expect(body).toEqual({})
  })
})
