import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'
import { holdReplies, makeAgent, ME, renderPage, sent, stubApi } from '../../test/utils'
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
}

/** The heading of the « Nouveautés » card, with its count of unread news. */
const newsHeading = () => screen.getByRole('heading', { name: 'Nouveautés' })
/** The bell at the top of the page, with its dot when there is news to read. */
const bell = () => screen.getByRole('link', { name: /^Mes alertes/ })

const CHAT = {
  id: 'c'.repeat(32),
  title: 'Budget à Nancy',
  created_at: 1,
  updated_at: 1_765_000_000,
}

describe('HomePage', () => {
  it('shows where to pick up: chats, news, searches, agents', async () => {
    stubApi({
      'GET /api/v1/chats': () => ({ body: [CHAT] }),
      'GET /api/v1/me/searches': () => ({
        body: [{ id: 's1', name: 'Vue mer', query: 'city=La+Ciotat', created_at: 1 }],
      }),
      'GET /api/v1/notifications': () => ({ body: { unread: 1, items: [NEWS] } }),
      'GET /api/v1/agents': () => ({ body: [makeAgent('a1', { name: 'Le Conseiller budget' })] }),
      'GET /api/v1/me/favorites': () => ({ body: [FAVORITE] }),
    })
    renderPage(<HomePage me={ME} />)
    expect(await screen.findByRole('link', { name: /Budget à Nancy/ })).toHaveAttribute(
      'href',
      `/chat/${CHAT.id}`,
    )
    expect(await screen.findByRole('link', { name: /Maison à saisir/ })).toHaveAttribute(
      'href',
      '/annonces/ad1',
    )
    expect(screen.getByText('−10 % : 200 000 € → 180 000 €')).toBeInTheDocument()
    expect(newsHeading()).toHaveTextContent(/^Nouveautés · 1 non lue$/)
    const favorites = screen.getByRole('region', { name: 'Favoris' })
    expect(await within(favorites).findByRole('link', { name: /T3 vue mer/ })).toHaveAttribute(
      'href',
      '/annonces/fav1',
    )
    expect(await screen.findByRole('link', { name: 'Vue mer' })).toHaveAttribute(
      'href',
      '/annonces?city=La+Ciotat',
    )
    expect(await screen.findByRole('link', { name: /Le Conseiller budget/ })).toHaveAttribute(
      'href',
      `/chat?agent=${'a1'.padEnd(32, '0')}`,
    )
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
    expect(newsHeading()).toHaveTextContent(/^Nouveautés · 3 non lues$/)
    expect(bell()).toHaveAccessibleName('Mes alertes (3 non lues)')
    expect(bell().querySelector('span')).toBeInTheDocument()
  })

  it('greets by email without a name, and shows no count when all is read', async () => {
    stubApi()
    renderPage(<HomePage me={{ ...ME, name: ' ' }} />)
    expect(screen.getByRole('heading', { name: `Bonjour ${ME.email}` })).toBeInTheDocument()
    expect(await screen.findByText('Rien de neuf sur vos recherches.')).toBeInTheDocument()
    expect(newsHeading()).toHaveTextContent(/^Nouveautés$/)
    expect(bell()).toHaveAccessibleName('Mes alertes (0 non lues)')
    expect(bell().querySelector('span')).not.toBeInTheDocument()
  })

  it('says there is no favourite when they cannot be loaded', async () => {
    stubApi({ 'GET /api/v1/me/favorites': () => ({ status: 500, body: { detail: 'boom' } }) })
    renderPage(<HomePage me={ME} />)
    const favorites = screen.getByRole('region', { name: 'Favoris' })
    expect(await within(favorites).findByText('Aucun favori.')).toBeInTheDocument()
    expect(within(favorites).queryByRole('link')).not.toBeInTheDocument()
  })

  it('draws a placeholder in each card while its list loads', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/chats': hold.reply([CHAT]),
      'GET /api/v1/me/searches': hold.reply([]),
      'GET /api/v1/notifications': hold.reply({ unread: 0, items: [] }),
      'GET /api/v1/agents': hold.reply([]),
    })
    renderPage(<HomePage me={ME} />)
    for (const name of [
      'Chargement des conversations…',
      'Chargement des recherches…',
      'Chargement des nouveautés…',
      'Chargement des agents…',
    ]) {
      expect(screen.getByRole('status', { name })).toHaveAttribute('aria-busy', 'true')
    }
    expect(screen.queryByText('Aucune conversation pour l’instant.')).not.toBeInTheDocument()
    expect(screen.queryByText(/Sauvegardez une recherche/)).not.toBeInTheDocument()
    expect(screen.queryByText('Rien de neuf sur vos recherches.')).not.toBeInTheDocument()
    // Until the agents arrive, only the default one can be picked.
    const picker = screen.getByLabelText('Choisir un agent')
    expect(picker).toHaveValue('')
    expect(within(picker).getAllByRole('option')).toHaveLength(1)

    hold.release()
    expect(await screen.findByRole('link', { name: /Budget à Nancy/ })).toBeInTheDocument()
    expect(screen.queryByRole('status', { name: /^Chargement/ })).not.toBeInTheDocument()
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
    await user.type(question, 'Mon budget ?{Enter}')
    expect(question).toHaveValue('   Mon budget ?')
    await waitFor(() => expect(posts()).toBe(1))
    expect(ask).toBeDisabled()
    await user.keyboard('{Enter}')
    expect(posts()).toBe(1)
    hold.release()
  })

  it('says when the question could not be sent', async () => {
    stubApi({ 'POST /api/v1/chats': () => ({ status: 500, body: { detail: 'boom' } }) })
    renderPage(<HomePage me={ME} />)
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Votre question'), 'Mon budget ?{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Envoi impossible. Réessayez.')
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
