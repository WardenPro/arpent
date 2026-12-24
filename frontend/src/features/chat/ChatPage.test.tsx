import { QueryClient } from '@tanstack/react-query'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, onTestFinished, vi } from 'vitest'
import {
  holdReplies,
  liveStream,
  makeAgent,
  makeCard,
  makeDocument,
  makeMessage,
  makePage,
  renderPage,
  sent,
  stubApi,
} from '../../test/utils'
import type { Chat, ChatMessage } from '../../api/client'
import { ShellContext } from '../../lib/shell'
import { ChatPage } from './ChatPage'

const MODELS = {
  models: [
    {
      id: 'local/rapide',
      label: 'Rapide',
      provider: 'local',
      tools: true,
      default: true,
      price_level: 1,
    },
    {
      id: 'ant/deep',
      label: 'Approfondi',
      provider: 'ant',
      tools: true,
      default: false,
      price_level: 3,
    },
  ],
  council_default: null as string | null,
  problems: [],
}
const CHAT: Chat = {
  id: 'c'.repeat(32),
  title: 'Budget Nancy',
  model: null,
  council_model: null,
  agent_id: null,
  pending: false,
  created_at: 1,
  updated_at: 1,
}
const GENERAL = makeAgent('general', { name: 'L’Agent général', consults: true })
const FONCIER = makeAgent('foncier', { name: 'L’Analyste foncier', consults: false })
const BLOCK = {
  type: 'listings',
  title: 'Annonces à Nancy',
  listing_ids: ['a1', 'a2'],
  filters: { city: 'Nancy', property_type: 'apartment' },
  total: 12,
}

function page(path = `/chat/${CHAT.id}`) {
  return renderPage(<ChatPage />, {
    path,
    route: path.startsWith('/chat/') ? '/chat/:id' : '/chat',
  })
}

describe('ChatPage', () => {
  it('streams an answer with tools and the listings card, then shows the stored one', async () => {
    // A narrow screen, said rather than assumed: jsdom (31.2+) answers
    // matchMedia for its 1024px-wide window, where the picks would open on
    // the right by themselves (the wide-screen case below).
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: false,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    onTestFinished(() => {
      vi.unstubAllGlobals()
    })
    let stored: ChatMessage[] = []
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
      'GET /api/v1/listings/cards': () => ({
        body: [makeCard('a1', { city: 'Nancy' }), makeCard('a2', { city: 'Nancy' })],
      }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        expect(req.headers.get('X-CSRF-Token')).toBeDefined()
        expect(await req.json()).toEqual({ text: 'Budget ?', model: 'ant/deep', document_ids: [] })
        stored = [
          makeMessage(1, { content: 'Budget ?' }),
          makeMessage(2, {
            role: 'assistant',
            content: 'Votre budget : **182 600 €**.',
            tools: [{ name: 'borrowing_capacity', ok: true, duration_ms: 40, consulted: [] }],
            blocks: [BLOCK],
          }),
        ]
        return {
          sse: [
            ['tool_start', { id: 't1', name: 'borrowing_capacity', arguments: {} }],
            [
              'tool_end',
              { id: 't1', name: 'borrowing_capacity', ok: true, duration_ms: 40, preview: '' },
            ],
            ['token', { text: 'Votre budget : ' }],
            ['token', { text: '**182 600 €**.' }],
            ['ui_block', BLOCK],
            ['done', { text: '' }],
          ],
        }
      },
    })
    const { container } = page()
    expect(await screen.findByRole('heading', { name: 'Budget Nancy' })).toBeInTheDocument()
    await userEvent.selectOptions(await screen.findByLabelText('Modèle'), 'ant/deep')
    await userEvent.type(screen.getByLabelText('Votre message'), 'Budget ?{Enter}')
    expect(await screen.findByText('182 600 €')).toBeInTheDocument()
    // A conversation under way no longer wears the empty chat's backdrop.
    expect(container.querySelector('.empty-chat')).toBeNull()
    expect(screen.getByText('1 appel d’outil')).toBeInTheDocument()
    const card = await screen.findByRole('region', { name: 'Annonces à Nancy' })
    expect(within(card).getByRole('link', { name: 'Voir tous les résultats' })).toHaveAttribute(
      'href',
      '/annonces?city=Nancy&property_type=apartment',
    )
    expect(sent(spy)).toContain('GET /api/v1/listings/cards?ids=a1&ids=a2')
    // Ouvrir à droite: the selection beside the chat, closable.
    await userEvent.click(within(card).getByRole('button', { name: /Ouvrir à droite/ }))
    const right = screen.getByRole('complementary', { name: 'Annonces choisies' })
    expect(within(right).getByText(/2 annonces choisies/)).toBeInTheDocument()
    const divider = screen.getByRole('separator', { name: 'Redimensionner' })
    divider.focus()
    await userEvent.keyboard('{ArrowLeft}')
    expect(divider).toHaveAttribute('aria-valuenow', '45')
    await userEvent.keyboard('{Shift>}{ArrowLeft}{/Shift}')
    expect(divider).toHaveAttribute('aria-valuenow', '44')
    await userEvent.keyboard('{End}')
    expect(divider).toHaveAttribute('aria-valuenow', '75')
    // Only the handle drags: a pressed move elsewhere (a text selection) does not.
    const split = divider.parentElement!
    split.getBoundingClientRect = () => ({ left: 0, width: 1000 }) as DOMRect
    fireEvent.pointerMove(split, { buttons: 1, clientX: 400 })
    expect(divider).toHaveAttribute('aria-valuenow', '75')
    fireEvent.pointerDown(divider, { button: 0, pointerId: 1 })
    fireEvent.pointerMove(divider, { buttons: 1, clientX: 400, pointerId: 1 })
    expect(divider).toHaveAttribute('aria-valuenow', '40')
    fireEvent.pointerMove(divider, { buttons: 1, clientX: 50, pointerId: 1 })
    expect(divider).toHaveAttribute('aria-valuenow', '25') // never narrower than a quarter
    fireEvent.pointerUp(divider, { pointerId: 1 })
    fireEvent.pointerMove(divider, { buttons: 1, clientX: 600, pointerId: 1 })
    expect(divider).toHaveAttribute('aria-valuenow', '25')
    // The share is kept for the next split; a double click centres it again.
    expect(localStorage.getItem('arpent.split')).toBe('25')
    await userEvent.dblClick(divider)
    expect(divider).toHaveAttribute('aria-valuenow', '50')
    await userEvent.click(within(right).getByRole('button', { name: 'Fermer le panneau' }))
    expect(screen.queryByRole('complementary', { name: 'Annonces choisies' })).toBeNull()
  })

  describe('on a wide screen', () => {
    afterEach(() => vi.unstubAllGlobals())

    it('opens the picks on the right as they arrive, folds the rail, and explores', async () => {
      vi.stubGlobal('matchMedia', (query: string) => ({
        matches: query === '(min-width: 1024px)',
        media: query,
        addEventListener: () => {},
        removeEventListener: () => {},
      }))
      const foldRail = vi.fn()
      let stored: ChatMessage[] = []
      const spy = stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
        'GET /api/v1/listings/cards': () => ({
          body: [
            makeCard('a1', { city: 'Nancy', price: 200_000 }),
            makeCard('a2', { city: 'Nancy', price: 90_000 }),
          ],
        }),
        'GET /api/v1/listings': () => ({
          body: makePage([makeCard('s1'), makeCard('s2'), makeCard('s3')], { total: 12 }),
        }),
        [`POST /api/v1/chats/${CHAT.id}/messages`]: () => {
          stored = [
            makeMessage(1, { content: 'À Nancy ?' }),
            makeMessage(2, { role: 'assistant', content: 'Voici.', blocks: [BLOCK] }),
          ]
          return {
            sse: [
              ['ui_block', BLOCK],
              ['done', { text: 'Voici.' }],
            ],
          }
        },
      })
      renderPage(
        <ShellContext.Provider value={{ foldRail }}>
          <ChatPage />
        </ShellContext.Provider>,
        { path: `/chat/${CHAT.id}`, route: '/chat/:id' },
      )
      await userEvent.type(await screen.findByLabelText('Votre message'), 'À Nancy ?{Enter}')
      const right = await screen.findByRole('complementary', { name: 'Annonces choisies' })
      expect(foldRail).toHaveBeenCalledOnce()
      expect(within(right).getByRole('heading', { name: 'Nancy' })).toBeInTheDocument()
      expect(within(right).getByText('2 annonces choisies par l’assistant')).toBeInTheDocument()
      // The picks, in the assistant's order, then by price on demand.
      const prices = () =>
        within(right)
          .getAllByRole('article')
          .map((a) => a.textContent)
      await waitFor(() => expect(within(right).getAllByRole('article')).toHaveLength(2))
      expect(prices()[0]).toMatch(/200\s000/)
      await userEvent.selectOptions(within(right).getByLabelText('Trier par'), 'price_asc')
      expect(prices()[0]).toMatch(/90\s000/)
      // The whole search they came from, with its chips, without leaving the chat.
      await userEvent.click(within(right).getByRole('button', { name: 'Voir toutes les annonces' }))
      expect(within(right).getByText('Toutes les annonces de sa recherche')).toBeInTheDocument()
      await waitFor(() => expect(within(right).getAllByRole('article')).toHaveLength(3))
      expect(within(right).getByRole('button', { name: /Retirer Nancy/ })).toBeInTheDocument()
      expect(sent(spy).some((r) => r.startsWith('GET /api/v1/listings?city=Nancy'))).toBe(true)
      expect(within(right).getByRole('link', { name: 'Ouvrir en plein écran' })).toHaveAttribute(
        'href',
        '/annonces?city=Nancy&property_type=apartment',
      )
      // The card says where its picks are, and closes them.
      const opened = screen.getByRole('button', { name: /Ouvert à droite/ })
      expect(opened).toHaveAttribute('aria-pressed', 'true')
      await userEvent.click(opened)
      expect(screen.queryByRole('complementary', { name: 'Annonces choisies' })).toBeNull()
      expect(screen.getByRole('button', { name: /Ouvrir à droite/ })).toHaveAttribute(
        'aria-pressed',
        'false',
      )
    })
  })

  it('a first message creates the conversation, then sends it there', async () => {
    const creating = holdReplies()
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({
        body: { models: [MODELS.models[0]], problems: [] },
      }),
      'POST /api/v1/chats': creating.reply(CHAT),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({
        sse: [
          ['token', { text: 'Bonjour.' }],
          ['done', { text: 'Bonjour.' }],
        ],
      }),
    })
    const { location, container } = renderPage(<ChatPage />, {
      path: '/chat',
      route: '/chat/:id?',
    })
    expect(await screen.findByText('Que cherchez-vous ?')).toBeInTheDocument()
    // The empty chat wears the mosaic backdrop (mosaic.css), the conversation does not.
    const column = container.querySelector('.empty-chat')
    expect(column).toHaveClass('flex', 'h-full', 'flex-col')
    expect(await screen.findByText('Rapide')).toBeInTheDocument()
    expect(screen.queryByLabelText('Modèle')).toBeNull()
    expect(screen.getByLabelText('Votre message')).toHaveAttribute(
      'placeholder',
      'Répondre à Assistant…',
    )
    await userEvent.type(screen.getByLabelText('Votre message'), 'Salut')
    await userEvent.click(screen.getByRole('button', { name: 'Envoyer' }))
    await userEvent.type(screen.getByLabelText('Votre message'), 'Suite{Enter}')
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeDisabled()
    expect(sent(spy).filter((path) => path === 'POST /api/v1/chats')).toHaveLength(1)
    expect(sent(spy).some((path) => path.startsWith('GET /api/v1/chats/'))).toBe(false)
    creating.release()
    await waitFor(() => expect(location.current).toBe(`/chat/${CHAT.id}`))
    await waitFor(() => expect(sent(spy)).toContain(`POST /api/v1/chats/${CHAT.id}/messages`))
  })

  it('starts a conversation with an agent and keeps showing it', async () => {
    const agent = makeAgent('af', { name: 'L’Analyste foncier', description: 'Terrains.' })
    let created: unknown = null
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/agents/${agent.id}`]: () => ({ body: agent }),
      'POST /api/v1/chats': async (_u, req) => {
        created = await req.json()
        return { status: 201, body: { ...CHAT, agent_id: agent.id } }
      },
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: { chat: { ...CHAT, agent_id: agent.id }, messages: [] },
      }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({
        sse: [['done', { text: '' }]],
      }),
    })
    const { location } = renderPage(<ChatPage />, {
      path: `/chat?agent=${agent.id}`,
      route: '/chat/:id?',
    })
    expect(await screen.findByText('Terrains.')).toBeInTheDocument()
    expect(screen.getByText('L’Analyste foncier')).toBeInTheDocument()
    expect(screen.getByText('avec L’Analyste foncier')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Votre message'), 'Un terrain à Fessy{Enter}')
    await waitFor(() => expect(location.current).toBe(`/chat/${CHAT.id}`))
    expect(created).toEqual({ agent_id: agent.id })
    expect(await screen.findByText('avec L’Analyste foncier')).toBeInTheDocument()
  })

  it('goes to the general agent when nobody was chosen, and still asks what is wanted', async () => {
    let created: unknown = null
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      'GET /api/v1/agents': () => ({ body: [FONCIER, GENERAL] }),
      'POST /api/v1/chats': async (_u, req) => {
        created = await req.json()
        return { status: 201, body: { ...CHAT, agent_id: GENERAL.id } }
      },
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({ sse: [['done', { text: '' }]] }),
    })
    const { location } = page('/chat')
    expect(await screen.findByText('avec L’Agent général')).toBeInTheDocument()
    expect(screen.getByText('Que cherchez-vous ?')).toBeInTheDocument()
    expect(screen.queryByText(GENERAL.description)).toBeNull()
    expect(screen.getByLabelText('Modèle des spécialistes')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Votre message'), 'Un T3 à Annecy{Enter}')
    await waitFor(() => expect(location.current).toBe(`/chat/${CHAT.id}`))
    // Left out, not null (the assistant alone): the server gives it to the general agent.
    expect(created).toEqual({})
  })

  it('joins documents with « + » and from the Documents page link', async () => {
    const docs = [
      makeDocument('compromis'),
      makeDocument('dpe'),
      makeDocument('scan', { chars: 0 }),
      makeDocument('offre'),
    ]
    const ids = (names: string[]) => names.map((n) => n.padEnd(32, '0'))
    let body: unknown = null
    let stored: ChatMessage[] = []
    stubApi({
      'GET /api/v1/assistant/models': () => ({
        body: { models: [MODELS.models[0]], problems: [] },
      }),
      'GET /api/v1/documents': () => ({ body: docs }),
      'POST /api/v1/chats': () => ({ status: 201, body: CHAT }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        body = await req.json()
        stored = [
          makeMessage(1, {
            content: 'Relis',
            documents: [{ id: ids(['dpe'])[0]!, name: 'dpe.pdf', image: false }],
          }),
        ]
        return { sse: [['done', { text: 'Lu.' }]] }
      },
    })
    renderPage(<ChatPage />, {
      path: `/chat?document=${ids(['compromis'])[0]}`,
      route: '/chat/:id?',
    })
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    expect(within(joined).getByText('compromis.pdf')).toBeInTheDocument()

    await userEvent.click(screen.getByRole('button', { name: 'Joindre un document' }))
    const menu = await screen.findByRole('list', { name: 'Vos documents' })
    // Already joined and unreadable documents are not offered.
    expect(
      within(menu)
        .getAllByRole('button')
        .map((b) => b.textContent),
    ).toEqual(['dpe.pdf', 'offre.pdf'])
    await userEvent.click(within(menu).getByText('dpe.pdf'))
    await userEvent.click(screen.getByRole('button', { name: 'Joindre un document' }))
    await userEvent.click(
      within(await screen.findByRole('list', { name: 'Vos documents' })).getByText('offre.pdf'),
    )
    expect(screen.getByRole('button', { name: 'Joindre un document' })).toBeDisabled()
    await userEvent.click(screen.getByRole('button', { name: 'Retirer offre.pdf' }))

    await userEvent.type(screen.getByLabelText('Votre message'), 'Relis{Enter}')
    await waitFor(() => expect(body).not.toBeNull())
    expect(body).toEqual({
      text: 'Relis',
      model: null,
      document_ids: ids(['compromis', 'dpe']),
    })
    const bubble = await screen.findByText('Relis')
    expect(within(bubble.closest('li') as HTMLElement).getByText(/dpe\.pdf/)).toBeInTheDocument()
  })

  it('sends a new PDF from the composer and joins it', async () => {
    const fresh = makeDocument('nouveau')
    const { release, reply } = holdReplies()
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      'POST /api/v1/documents': reply(fresh),
    })
    page()
    await userEvent.click(await screen.findByRole('button', { name: 'Joindre un document' }))
    expect(await screen.findByText('Aucun autre document lisible.')).toBeInTheDocument()
    const input = screen.getByLabelText('Choisir un PDF ou une image à joindre')
    expect(input).toHaveAttribute(
      'accept',
      'application/pdf,.pdf,image/png,image/jpeg,image/gif,image/webp',
    )
    // A change without a file (the dialog cancelled) sends nothing.
    fireEvent.change(input, { target: { files: [] } })
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.queryByRole('alert')).toBeNull()
    expect(sent(spy)).not.toContain('POST /api/v1/documents')
    expect(screen.getByRole('button', { name: 'Envoyer un PDF ou une image…' })).toBeEnabled()
    const file = new File(['%PDF-1.4'], 'nouveau.pdf', { type: 'application/pdf' })
    await userEvent.upload(input, file)
    expect(await screen.findByRole('button', { name: 'Envoi du fichier…' })).toBeDisabled()
    release()
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    expect(within(joined).getByText('nouveau.pdf')).toBeInTheDocument()
  })

  it('closes the document menu on a click elsewhere, on focus elsewhere and on Escape', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
    })
    page()
    const plus = await screen.findByRole('button', { name: 'Joindre un document' })
    const field = screen.getByLabelText('Votre message')

    await userEvent.click(plus)
    expect(await screen.findByText('Aucun autre document lisible.')).toBeInTheDocument()
    await userEvent.click(field)
    expect(screen.queryByRole('list', { name: 'Vos documents' })).not.toBeInTheDocument()
    expect(field).toHaveFocus()

    await userEvent.click(plus)
    expect(await screen.findByRole('list', { name: 'Vos documents' })).toBeInTheDocument()
    await userEvent.keyboard('{Escape}')
    expect(screen.queryByRole('list', { name: 'Vos documents' })).not.toBeInTheDocument()
    expect(plus).toHaveFocus()

    await userEvent.click(plus)
    expect(await screen.findByRole('list', { name: 'Vos documents' })).toBeInTheDocument()
    field.focus()
    await waitFor(() =>
      expect(screen.queryByRole('list', { name: 'Vos documents' })).not.toBeInTheDocument(),
    )
  })

  it('shows provider errors, a missing configuration and a missing chat', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: { models: [], problems: [] } }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({
        status: 400,
        body: { detail: 'modèle inconnu ou assistant non configuré' },
      }),
    })
    const view = page()
    expect(await screen.findByText(/Aucun modèle n’est configuré/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Modèle')).toBeNull()
    await userEvent.type(screen.getByLabelText('Votre message'), 'x{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('assistant non configuré')
    view.unmount()
    stubApi({ '/api/v1/chats/*': () => ({ status: 404, body: { detail: 'introuvable' } }) })
    page()
    expect(
      await screen.findByRole('heading', { name: 'Conversation introuvable' }),
    ).toBeInTheDocument()
  })

  it('a stream error mid-answer stays visible', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({
        sse: [
          ['token', { text: 'Je ' }],
          ['error', { message: 'le fournisseur a répondu 401 : bad key' }],
        ],
      }),
    })
    page()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'x{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('401')
  })

  describe('on a bad connection', () => {
    const question = makeMessage(1, { content: 'Annonces à Nancy ?' })
    const piece = (id: number, content: string) =>
      makeMessage(id, { role: 'assistant', content, created_at: 1 })
    const running = { status: 'running', created_at: 1, started_at: 1 }
    const told = (events: [string, unknown][]) => ({
      question: 'Annonces à Nancy ?',
      started_at: Date.now() / 1000 - 75,
      baseline: 0,
      events: events.map(([event, data]) => ({ event, data })),
    })

    it('a dropped connection goes back to the answer the server goes on writing', async () => {
      const line = liveStream()
      let stored: unknown = { chat: CHAT, messages: [] }
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: stored }),
        [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({
          sse: [['token', { text: 'Je cherche' }]],
        }),
        [`GET /api/v1/chats/${CHAT.id}/stream`]: () => ({ stream: line.stream }),
      })
      page()
      await userEvent.type(
        await screen.findByLabelText('Votre message'),
        'Annonces à Nancy ?{Enter}',
      )
      expect(await screen.findByText(/Connexion perdue, reconnexion en cours/)).toBeInTheDocument()
      expect(screen.getByText('Je cherche')).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'Arrêter la réponse' })).toBeInTheDocument()
      line.say('turn', told([['token', { text: 'Je cherche. Deux biens' }]]))
      expect(await screen.findByText('Je cherche. Deux biens')).toBeInTheDocument()
      expect(screen.getByText(/L’agent réfléchit depuis/)).toBeInTheDocument()
      expect(screen.queryByText(/Connexion perdue/)).not.toBeInTheDocument()
      stored = { chat: CHAT, messages: [question, piece(2, 'Je cherche. Deux biens à voir.')] }
      line.say('done', { text: '' })
      line.end()
      expect(await screen.findByText('Je cherche. Deux biens à voir.')).toBeInTheDocument()
      expect(screen.queryByText(/réfléchit/)).not.toBeInTheDocument()
      expect(screen.getAllByText('Annonces à Nancy ?')).toHaveLength(1)
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    it('a page reloaded mid-answer finds the words and cards not stored yet', async () => {
      const line = liveStream()
      const spy = stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: {
            chat: { ...CHAT, pending: true },
            pending: running,
            messages: [question, piece(2, 'Je cherche.')],
          },
        }),
        [`GET /api/v1/chats/${CHAT.id}/stream`]: () => ({ stream: line.stream }),
      })
      page()
      line.say(
        'turn',
        told([
          ['token', { text: 'Je cherche.' }],
          ['tool_start', { id: 't1', name: 'dvf', arguments: {} }],
          ['token', { text: 'Deux biens' }],
        ]),
      )
      expect(await screen.findByText('Deux biens')).toBeInTheDocument()
      // Once each: the stored steps give way to the answer told from its first word.
      expect(screen.getAllByText('Je cherche.')).toHaveLength(1)
      expect(screen.getAllByText('Annonces à Nancy ?')).toHaveLength(1)
      expect(screen.getByText('1 appel d’outil')).toBeInTheDocument()
      expect(screen.getByText(/réfléchit depuis 1 min 1\d s/)).toBeInTheDocument()
      line.say('token', { text: ' à Nancy.' })
      expect(await screen.findByText('Deux biens à Nancy.')).toBeInTheDocument()
      expect(sent(spy).filter((r) => r.endsWith('/stream'))).toHaveLength(1)
    })

    it('a question that never got there says so', async () => {
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
        [`POST /api/v1/chats/${CHAT.id}/messages`]: () => {
          throw new TypeError('Failed to fetch')
        },
        [`GET /api/v1/chats/${CHAT.id}/stream`]: () => ({ status: 204 }),
      })
      page()
      await userEvent.type(await screen.findByLabelText('Votre message'), 'Nancy ?{Enter}')
      expect(await screen.findByRole('alert', {}, { timeout: 3_000 })).toHaveTextContent(
        'votre message n’est pas parti',
      )
      expect(screen.getByText('Nancy ?')).toBeInTheDocument()
    })

    it.each([
      ['the site stopped', [question]],
      ['the site stopped after a first step', [question, piece(2, 'Je cherche.')]],
      ['nothing was stored', []],
    ])('an answer that will never come says why: %s', async (_, messages) => {
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: { chat: CHAT, messages, pending: null, failure: 'le site s’est arrêté' },
        }),
      })
      page()
      expect(await screen.findByRole('alert')).toHaveTextContent('le site s’est arrêté')
      expect(screen.queryByText(/réfléchit/)).not.toBeInTheDocument()
      expect(screen.queryByText('Que cherchez-vous ?')).not.toBeInTheDocument()
    })

    it('a failure is not said over the next answer being written', async () => {
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: { chat: CHAT, messages: [question], pending: null, failure: 'arrêté' },
        }),
        [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({ stream: liveStream().stream }),
      })
      page()
      expect(await screen.findByRole('alert')).toBeInTheDocument()
      await userEvent.type(screen.getByLabelText('Votre message'), 'Encore ?{Enter}')
      expect(await screen.findByText(/réfléchit depuis/)).toBeInTheDocument()
      expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    })

    it('a conversation already read stays on the page when it cannot be read again', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      let reads = 0
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => {
          reads += 1
          if (reads === 2) throw new TypeError('Failed to fetch')
          return {
            body: { chat: CHAT, pending: running, messages: [question, piece(2, `Lu ${reads}`)] },
          }
        },
        // Written by the worker: no stream here, the page reads again now and then.
        [`GET /api/v1/chats/${CHAT.id}/stream`]: () => ({ status: 204 }),
      })
      page()
      expect(await screen.findByText('Lu 1')).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(3_100)
      expect(reads).toBe(2)
      expect(screen.getByText('Lu 1')).toBeInTheDocument()
      expect(screen.queryByText('Conversation introuvable')).not.toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(3_100)
      expect(await screen.findByText('Lu 3')).toBeInTheDocument()
      vi.useRealTimers()
    })

    it('a conversation never read is asked for until the site answers', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      let up = false
      const spy = stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => {
          if (!up) throw new TypeError('Failed to fetch')
          return { body: { chat: CHAT, messages: [question] } }
        },
      })
      page()
      expect(await screen.findByRole('alert')).toHaveTextContent('Le serveur ne répond pas.')
      expect(screen.queryByText('Conversation introuvable')).not.toBeInTheDocument()
      const reads = () => sent(spy).filter((r) => r === `GET /api/v1/chats/${CHAT.id}`).length
      await vi.advanceTimersByTimeAsync(4_000)
      expect(reads()).toBe(1)
      await vi.advanceTimersByTimeAsync(1_100)
      expect(reads()).toBe(2)
      expect(screen.getByRole('alert')).toBeInTheDocument()
      up = true
      await vi.advanceTimersByTimeAsync(5_100)
      expect(await screen.findByText('Annonces à Nancy ?')).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(20_000)
      expect(reads()).toBe(3)
      vi.useRealTimers()
    })

    it('a conversation that is gone is not asked for again', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      const spy = stubApi({ '/api/v1/chats/*': () => ({ status: 404, body: { detail: 'non' } }) })
      page()
      expect(await screen.findByText('Conversation introuvable')).toBeInTheDocument()
      const before = sent(spy).length
      await vi.advanceTimersByTimeAsync(20_000)
      expect(sent(spy)).toHaveLength(before)
      vi.useRealTimers()
    })

    it('waits for the answer another tab asked for when its own question is refused', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      let asked = false
      let done = false
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: {
            chat: CHAT,
            pending: asked && !done ? running : null,
            messages: !asked ? [] : done ? [question, piece(2, 'Voici.')] : [question],
          },
        }),
        [`POST /api/v1/chats/${CHAT.id}/messages`]: () => {
          asked = true
          return { status: 409, body: { detail: 'une réponse est déjà en cours' } }
        },
      })
      page()
      await userEvent.type(await screen.findByLabelText('Votre message'), 'Et Metz ?{Enter}')
      expect(await screen.findByRole('alert')).toHaveTextContent('déjà en cours')
      expect(await screen.findByRole('button', { name: 'Arrêter la réponse' })).toBeInTheDocument()
      done = true
      await vi.advanceTimersByTimeAsync(3_100)
      expect(await screen.findByText('Voici.')).toBeInTheDocument()
      await userEvent.type(screen.getByLabelText('Votre message'), 'x')
      expect(screen.getByRole('button', { name: 'Envoyer' })).toBeEnabled()
      vi.useRealTimers()
    })

    it('does not read the conversation over and over while its answer streams', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      const line = liveStream()
      const spy = stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: { chat: CHAT, pending: running, messages: [question] },
        }),
        [`GET /api/v1/chats/${CHAT.id}/stream`]: () => ({ stream: line.stream }),
      })
      page()
      line.say('turn', told([['token', { text: 'Deux biens' }]]))
      expect(await screen.findByText('Deux biens')).toBeInTheDocument()
      await vi.advanceTimersByTimeAsync(15_000)
      const reads = sent(spy).filter((r) => r === `GET /api/v1/chats/${CHAT.id}`)
      expect(reads).toHaveLength(1)
      vi.useRealTimers()
    })
  })

  it('shows the new question while it is answered in a conversation that already has some', async () => {
    const hold = holdReplies()
    const earlier = [
      makeMessage(1, { content: 'Budget ?' }),
      makeMessage(2, { role: 'assistant', content: 'Voici.' }),
    ]
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: earlier } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async () => {
        await hold.reply(null)()
        return { sse: [['done', { text: '' }]] }
      },
    })
    page()
    expect(await screen.findByText('Voici.')).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('Votre message'), 'Et ensuite ?{Enter}')
    // Counted from the two stored messages: the new question is not taken for a stored one.
    expect(await screen.findByText('Et ensuite ?')).toBeInTheDocument()
    expect(screen.getByText(/L’agent réfléchit depuis/)).toBeInTheDocument()
    hold.release()
  })

  it('sends a message typed while the conversation still loads', async () => {
    const hold = holdReplies()
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: hold.reply({ chat: CHAT, messages: [] }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        bodies.push(await req.json())
        return { sse: [['done', { text: 'OK' }]] }
      },
    })
    page()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Vite{Enter}')
    await waitFor(() => expect(bodies).toEqual([{ text: 'Vite', model: null, document_ids: [] }]))
    hold.release()
  })

  it('checks a cached empty conversation before accepting a second question', async () => {
    const client = new QueryClient()
    client.setQueryData(['chat', CHAT.id], { chat: CHAT, messages: [], pending: null })
    const hold = holdReplies()
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: hold.reply({
        chat: CHAT,
        messages: [makeMessage(1, { content: 'Où investir ?' })],
        pending: null,
      }),
    })
    renderPage(<ChatPage />, { client, path: `/chat/${CHAT.id}`, route: '/chat/:id' })
    expect(
      screen.getByRole('status', { name: 'Chargement de la conversation…' }),
    ).toBeInTheDocument()
    expect(screen.queryByText('Que cherchez-vous ?')).toBeNull()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Suite{Enter}')
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeDisabled()
    expect(sent(spy)).not.toContain(`POST /api/v1/chats/${CHAT.id}/messages`)
    hold.release()
    expect(await screen.findByText('Où investir ?')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeEnabled()
  })

  it('draws the conversation as placeholders while it loads, then shows it', async () => {
    const hold = holdReplies()
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: hold.reply({ chat: CHAT, messages: [] }),
    })
    page()
    expect(screen.getByRole('status', { name: 'Chargement de la conversation…' })).toHaveAttribute(
      'aria-busy',
      'true',
    )
    expect(screen.queryByText('Que cherchez-vous ?')).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Nouvelle conversation' })).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByRole('heading', { name: 'Budget Nancy' })).toBeInTheDocument()
    expect(
      screen.queryByRole('status', { name: 'Chargement de la conversation…' }),
    ).not.toBeInTheDocument()
  })

  it('does not say no model is configured before the models are known', async () => {
    const hold = holdReplies()
    stubApi({ 'GET /api/v1/assistant/models': hold.reply({ models: [], problems: [] }) })
    renderPage(<ChatPage />, { path: '/chat', route: '/chat/:id?' })
    expect(screen.getByText('Que cherchez-vous ?')).toBeInTheDocument()
    expect(screen.queryByText(/Aucun modèle n’est configuré/)).not.toBeInTheDocument()

    hold.release()
    expect(await screen.findByText(/Aucun modèle n’est configuré/)).toBeInTheDocument()
  })

  describe('coming back to an answer written while away', () => {
    afterEach(() => vi.useRealTimers())

    it('shows the thinking time, then the answer once it is stored', async () => {
      vi.useFakeTimers({ shouldAdvanceTime: true })
      const now = Date.now() / 1000
      const question = makeMessage(1, { content: 'Dossier complet ?' })
      let done = false
      stubApi({
        'GET /api/v1/assistant/models': () => ({ body: MODELS }),
        [`GET /api/v1/chats/${CHAT.id}`]: () => ({
          body: done
            ? {
                chat: CHAT,
                pending: null,
                messages: [
                  question,
                  makeMessage(2, { role: 'assistant', content: 'Voici.', created_at: 1 }),
                ],
              }
            : {
                chat: { ...CHAT, pending: true },
                pending: { status: 'running', created_at: now - 75, started_at: now - 72 },
                messages: [question],
              },
        }),
      })
      // The first GET, before the question was stored, is still fresh on return.
      const client = new QueryClient({ defaultOptions: { queries: { staleTime: 60_000 } } })
      client.setQueryData(['chat', CHAT.id], { chat: CHAT, pending: null, messages: [] })
      renderPage(<ChatPage />, { client, path: `/chat/${CHAT.id}`, route: '/chat/:id' })
      expect(await screen.findByText(/L’agent réfléchit depuis 1 min 1\d s/)).toBeInTheDocument()
      // The next question can be typed, not sent: one answer at a time, which can be stopped.
      await userEvent.type(screen.getByLabelText('Votre message'), 'Et Metz ?')
      expect(screen.queryByRole('button', { name: 'Envoyer' })).toBeNull()
      expect(screen.getByRole('button', { name: 'Arrêter la réponse' })).toBeInTheDocument()
      done = true
      await vi.advanceTimersByTimeAsync(3_100)
      expect(await screen.findByText('Voici.')).toBeInTheDocument()
      expect(screen.queryByText(/réfléchit depuis/)).not.toBeInTheDocument()
    })
  })
})

describe('stopping the agent', () => {
  const question = makeMessage(1, { content: 'Dossier complet ?' })
  const cut = makeMessage(2, {
    role: 'assistant',
    content: 'Je regarde',
    stopped: true,
    created_at: 1,
  })

  it('stops the answer being streamed and keeps what it said', async () => {
    const hold = holdReplies()
    let stored: ChatMessage[] = []
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: stored } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async () => {
        await hold.reply(null)()
        stored = [question, cut]
        return {
          sse: [
            ['token', { text: 'Je regarde' }],
            ['stopped', {}],
          ],
        }
      },
      [`POST /api/v1/chats/${CHAT.id}/stop`]: () => {
        hold.release()
        return { status: 204 }
      },
    })
    page()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Dossier complet ?{Enter}')
    const stop = await screen.findByRole('button', { name: 'Arrêter la réponse' })
    const field = screen.getByLabelText('Votre message')
    await userEvent.type(field, 'Suite{Enter}')
    expect(field).toHaveValue('Suite')
    await userEvent.click(stop)
    expect(await screen.findByText('Réponse interrompue.')).toBeInTheDocument()
    expect(screen.getByText('Je regarde')).toBeInTheDocument()
    expect(sent(spy)).toContain(`POST /api/v1/chats/${CHAT.id}/stop`)
    // Free again: the next question can be sent.
    await userEvent.type(screen.getByLabelText('Votre message'), 'Et Metz ?')
    expect(screen.getByRole('button', { name: 'Envoyer' })).toBeEnabled()
  })

  it('stops an answer being written while the page was closed', async () => {
    let stopped = false
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: stopped
          ? { chat: CHAT, pending: null, messages: [question, cut] }
          : {
              chat: { ...CHAT, pending: true },
              pending: { status: 'running', created_at: 1, started_at: 1 },
              messages: [question],
            },
      }),
      [`POST /api/v1/chats/${CHAT.id}/stop`]: () => {
        stopped = true
        return { status: 204 }
      },
    })
    page()
    const stop = await screen.findByRole('button', { name: 'Arrêter la réponse' })
    const field = screen.getByLabelText('Votre message')
    await userEvent.type(field, 'Suite{Enter}')
    expect(field).toHaveValue('Suite')
    await userEvent.click(stop)
    expect(await screen.findByText('Réponse interrompue.')).toBeInTheDocument()
    expect(screen.queryByText(/réfléchit depuis/)).not.toBeInTheDocument()
  })
})

describe('the draft', () => {
  it('is kept when the page is left and found again on coming back', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
    })
    const first = page()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Maison à Metz, 3 ch')
    first.unmount()
    page()
    expect(await screen.findByLabelText('Votre message')).toHaveValue('Maison à Metz, 3 ch')
  })

  it('is kept per agent before the conversation exists, and apart without one', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      'GET /api/v1/agents': () => ({ body: [GENERAL, FONCIER] }),
      [`GET /api/v1/agents/${FONCIER.id}`]: () => ({ body: FONCIER }),
    })
    const first = page('/chat')
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Sans agent')
    // The general agent, known since, does not move the draft.
    expect(await screen.findByText('avec L’Agent général')).toBeInTheDocument()
    expect(screen.getByLabelText('Votre message')).toHaveValue('Sans agent')
    expect(sessionStorage.getItem('arpent.draft.new:')).toContain('Sans agent')
    first.unmount()
    page(`/chat?agent=${FONCIER.id}`)
    const box = await screen.findByLabelText('Votre message')
    expect(box).toHaveValue('')
    await userEvent.type(box, 'Un terrain')
    expect(sessionStorage.getItem(`arpent.draft.new:${FONCIER.id}`)).toContain('Un terrain')
  })

  it('belongs to its conversation and is cleared once sent', async () => {
    const other = 'd'.repeat(32)
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`GET /api/v1/chats/${other}`]: () => ({
        body: { chat: { ...CHAT, id: other }, messages: [] },
      }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: () => ({ sse: [['done', { text: 'Oui.' }]] }),
    })
    const first = page()
    await userEvent.type(await screen.findByLabelText('Votre message'), 'Brouillon')
    first.unmount()
    const second = page(`/chat/${other}`)
    expect(await screen.findByLabelText('Votre message')).toHaveValue('')
    second.unmount()
    page()
    const box = await screen.findByLabelText('Votre message')
    expect(box).toHaveValue('Brouillon')
    await userEvent.type(box, '{Enter}')
    await waitFor(() => expect(box).toHaveValue(''))
    expect(sessionStorage.getItem(`arpent.draft.${CHAT.id}`)).toBeNull()
  })
})

describe('the specialists’ model of the general agent', () => {
  /** A conversation with `agent`, its stored choices, and the models the file offers. */
  function conversation(agent = GENERAL, stored: Partial<typeof CHAT> = {}, models = MODELS) {
    return stubApi({
      'GET /api/v1/assistant/models': () => ({ body: models }),
      [`GET /api/v1/agents/${agent.id}`]: () => ({ body: agent }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: { chat: { ...CHAT, agent_id: agent.id, ...stored }, messages: [] },
      }),
    })
  }

  it('is offered with the general agent only, each model with its relative price', async () => {
    const spy = conversation(FONCIER)
    page()
    await waitFor(() => expect(sent(spy)).toContain(`GET /api/v1/agents/${FONCIER.id}`))
    expect(await screen.findByLabelText('Modèle')).toBeInTheDocument()
    expect(screen.queryByLabelText('Modèle des spécialistes')).toBeNull()
    // The conversation has its agent: the list, there to find the default one, is not asked.
    expect(sent(spy)).not.toContain('GET /api/v1/agents')
  })

  it('lists the default and each model, priced relatively, for the general agent', async () => {
    conversation()
    page()
    const choice = await screen.findByLabelText('Modèle des spécialistes')
    expect(
      within(choice)
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Comme l’agent général', 'Rapide · $', 'Approfondi · $$$'])
    expect(
      within(screen.getByLabelText('Modèle'))
        .getAllByRole('option')
        .map((o) => o.textContent),
    ).toEqual(['Rapide · $', 'Approfondi · $$$'])
  })

  it('names the model the file gives the specialists as the default', async () => {
    conversation(GENERAL, {}, { ...MODELS, council_default: 'ant/deep' })
    page()
    const choice = await screen.findByLabelText('Modèle des spécialistes')
    expect(within(choice).getAllByRole('option')[0]).toHaveTextContent('Par défaut : Approfondi')
  })

  it('is sent with the message, so the conversation keeps it', async () => {
    let body: unknown = null
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/agents/${GENERAL.id}`]: () => ({ body: GENERAL }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: { chat: { ...CHAT, agent_id: GENERAL.id }, messages: [] },
      }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        body = await req.json()
        return {
          sse: [
            ['token', { text: 'OK' }],
            ['done', { text: 'OK' }],
          ],
        }
      },
    })
    page()
    await userEvent.selectOptions(
      await screen.findByLabelText('Modèle des spécialistes'),
      'ant/deep',
    )
    await userEvent.type(screen.getByLabelText('Votre message'), 'Ce terrain ?{Enter}')
    await waitFor(() =>
      expect(body).toEqual({
        text: 'Ce terrain ?',
        model: null,
        document_ids: [],
        council_model: 'ant/deep',
      }),
    )
    expect(sent(spy)).toContain(`POST /api/v1/chats/${CHAT.id}/messages`)
  })

  it('restores the choices a conversation stored, and drops one the file no longer offers', async () => {
    conversation(GENERAL, { model: 'ant/deep', council_model: 'ant/deep' })
    page()
    expect(await screen.findByLabelText('Modèle')).toHaveValue('ant/deep')
    expect(await screen.findByLabelText('Modèle des spécialistes')).toHaveValue('ant/deep')
  })

  it('shows the model set in the agent’s settings, not the file’s default', async () => {
    conversation({ ...FONCIER, model: 'ant/deep' })
    page()
    await waitFor(() => expect(screen.getByLabelText('Modèle')).toHaveValue('ant/deep'))
  })

  it('puts the conversation’s own model before the agent’s', async () => {
    const agent = makeAgent('perso', { model: 'local/rapide' })
    conversation(agent, { model: 'ant/deep' })
    page()
    expect(await screen.findByLabelText('Modèle')).toHaveValue('ant/deep')
  })

  it('ignores an agent model the file no longer offers', async () => {
    const spy = conversation({ ...FONCIER, model: 'gone/x' })
    page()
    await waitFor(() => expect(sent(spy)).toContain(`GET /api/v1/agents/${FONCIER.id}`))
    expect(await screen.findByLabelText('Modèle')).toHaveValue('local/rapide')
  })

  // Sent, the agent's model or the file's default would become the conversation's own,
  // and a later change of the agent's settings or of the file would never reach it.
  it('shows the agent’s model but sends only a model picked on the page', async () => {
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      [`GET /api/v1/agents/${FONCIER.id}`]: () => ({ body: { ...FONCIER, model: 'ant/deep' } }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: { chat: { ...CHAT, agent_id: FONCIER.id }, messages: [] },
      }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        bodies.push(await req.json())
        return { sse: [['done', { text: 'OK' }]] }
      },
    })
    page()
    await waitFor(() => expect(screen.getByLabelText('Modèle')).toHaveValue('ant/deep'))
    await userEvent.type(screen.getByLabelText('Votre message'), 'Un{Enter}')
    await waitFor(() => expect(bodies).toEqual([{ text: 'Un', model: null, document_ids: [] }]))
    await userEvent.selectOptions(screen.getByLabelText('Modèle'), 'local/rapide')
    await userEvent.type(screen.getByLabelText('Votre message'), 'Deux{Enter}')
    await waitFor(() => expect(bodies).toHaveLength(2))
    expect(bodies[1]).toEqual({ text: 'Deux', model: 'local/rapide', document_ids: [] })
  })

  it('sends the model picked before a new conversation exists, and only that one', async () => {
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      'POST /api/v1/chats': () => ({ status: 201, body: CHAT }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        bodies.push(await req.json())
        return { sse: [['done', { text: 'OK' }]] }
      },
    })
    renderPage(<ChatPage />, { path: '/chat', route: '/chat/:id?' })
    await userEvent.selectOptions(await screen.findByLabelText('Modèle'), 'ant/deep')
    await userEvent.type(screen.getByLabelText('Votre message'), 'Salut{Enter}')
    await waitFor(() =>
      expect(bodies).toEqual([{ text: 'Salut', model: 'ant/deep', document_ids: [] }]),
    )
  })

  it('sends no model for a new conversation when none was picked', async () => {
    const bodies: unknown[] = []
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: MODELS }),
      'POST /api/v1/chats': () => ({ status: 201, body: CHAT }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      [`POST /api/v1/chats/${CHAT.id}/messages`]: async (_u, req) => {
        bodies.push(await req.json())
        return { sse: [['done', { text: 'OK' }]] }
      },
    })
    renderPage(<ChatPage />, { path: '/chat', route: '/chat/:id?' })
    expect(await screen.findByLabelText('Modèle')).toHaveValue('local/rapide')
    await userEvent.type(screen.getByLabelText('Votre message'), 'Salut{Enter}')
    await waitFor(() => expect(bodies).toEqual([{ text: 'Salut', model: null, document_ids: [] }]))
  })

  it('falls back to the default when the stored choice is not offered any more', async () => {
    conversation(GENERAL, { council_model: 'gone/x' })
    page()
    expect(await screen.findByLabelText('Modèle des spécialistes')).toHaveValue('')
  })
})

type Upload = NonNullable<Parameters<typeof stubApi>[0]>[string]

describe('images pasted or dropped in the composer', () => {
  const VISION = {
    ...MODELS,
    models: [
      { ...MODELS.models[0], vision: true },
      { ...MODELS.models[1], vision: false },
    ],
  }
  const IMAGE = makeDocument('capture', { name: 'Image collée.png', media_type: 'image/png' })
  const shot = (name = 'image.png') => new File(['png'], name, { type: 'image/png' })

  function composer(
    upload: Upload = () => ({
      status: 201,
      body: IMAGE,
    }),
  ) {
    const spy = stubApi({
      'GET /api/v1/assistant/models': () => ({ body: VISION }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({ body: { chat: CHAT, messages: [] } }),
      'POST /api/v1/documents': upload,
    })
    page()
    return spy
  }

  it('joins a pasted screenshot, shown as a thumbnail', async () => {
    const spy = composer()
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    expect(within(joined).getByText('Image collée.png')).toBeInTheDocument()
    expect(within(joined).getByTestId('vignette')).toHaveAttribute(
      'src',
      `/api/v1/documents/${IMAGE.id}/file`,
    )
    expect(sent(spy)).toContain('POST /api/v1/documents')
    expect(screen.queryByRole('note')).toBeNull()
  })

  it('leaves a paste without an image to the field', async () => {
    const spy = composer()
    const field = await screen.findByLabelText('Votre message')
    const text = new File(['x'], 'a.txt', { type: 'text/plain' })
    expect(fireEvent.paste(field, { clipboardData: { files: [text] } })).toBe(true)
    // Text and an image copied together: the image joins.
    expect(fireEvent.paste(field, { clipboardData: { files: [text, shot()] } })).toBe(false)
    await screen.findByRole('list', { name: 'Documents joints' })
    expect(sent(spy).filter((r) => r === 'POST /api/v1/documents')).toHaveLength(1)
  })

  it('joins dropped images and PDFs, and ignores other files', async () => {
    const pdf = makeDocument('offre')
    let n = 0
    const spy = composer(() => ({ status: 201, body: n++ ? pdf : IMAGE }))
    const form = (await screen.findByLabelText('Votre message')).closest('form')!
    expect(form.className).not.toMatch(/ border-accent( |$)/)
    expect(fireEvent.dragOver(form, { dataTransfer: { types: ['Files'], files: [] } })).toBe(false)
    expect(form.className).toMatch(/ border-accent( |$)/)
    fireEvent.dragLeave(form)
    expect(form.className).not.toMatch(/ border-accent( |$)/)
    expect(fireEvent.dragOver(form, { dataTransfer: { types: ['text/plain'], files: [] } })).toBe(
      true,
    )
    expect(form.className).toContain('border-line')
    fireEvent.dragOver(form, { dataTransfer: { types: ['Files'], files: [] } })
    const files = [
      shot('a.png'),
      new File(['%PDF'], 'offre.pdf', { type: 'application/pdf' }),
      new File(['x'], 'note.txt', { type: 'text/plain' }),
    ]
    // Taken by the page: the browser does not open the file instead.
    expect(fireEvent.drop(form, { dataTransfer: { types: ['Files'], files } })).toBe(false)
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    await waitFor(() => expect(within(joined).getAllByRole('listitem')).toHaveLength(2))
    expect(within(joined).getByText('offre.pdf')).toBeInTheDocument()
    expect(sent(spy).filter((r) => r === 'POST /api/v1/documents')).toHaveLength(2)
    expect(form.className).toContain('border-line')
  })

  it('drops nothing when no file is a PDF or an image', async () => {
    const spy = composer()
    const form = (await screen.findByLabelText('Votre message')).closest('form')!
    const files = [new File(['x'], 'note.txt', { type: 'text/plain' })]
    fireEvent.drop(form, { dataTransfer: { types: ['Files'], files } })
    await new Promise((r) => setTimeout(r, 20))
    expect(sent(spy)).not.toContain('POST /api/v1/documents')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('joins as many as there is room for, without a word', async () => {
    let n = 0
    composer(() => ({ status: 201, body: makeDocument(`i${n++}`, { media_type: 'image/png' }) }))
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot(), shot(), shot()] } })
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    await waitFor(() => expect(within(joined).getAllByRole('listitem')).toHaveLength(3))
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('joins three at most, and says so', async () => {
    let n = 0
    const spy = composer(() => ({
      status: 201,
      body: makeDocument(`img${n++}`, { media_type: 'image/png' }),
    }))
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot(), shot(), shot(), shot()] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('3 documents au plus par message')
    const joined = await screen.findByRole('list', { name: 'Documents joints' })
    await waitFor(() => expect(within(joined).getAllByRole('listitem')).toHaveLength(3))
    expect(sent(spy).filter((r) => r === 'POST /api/v1/documents')).toHaveLength(3)
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent('3 documents au plus par message'),
    )
    expect(sent(spy).filter((r) => r === 'POST /api/v1/documents')).toHaveLength(3)
  })

  it('says why the server refused the image, or why a PDF cannot be read', async () => {
    let n = 0
    composer(() =>
      n++
        ? { status: 201, body: makeDocument('scan', { name: 'scan.pdf', chars: 0 }) }
        : { status: 400, body: { detail: 'image trop grande (8000 pixels de côté au plus)' } },
    )
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    expect(await screen.findByRole('alert')).toHaveTextContent('image trop grande')
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    await waitFor(() => expect(screen.getByRole('alert')).toHaveTextContent('scan.pdf : Aucun'))
    expect(screen.queryByRole('list', { name: 'Documents joints' })).toBeNull()
  })

  it('shows that the file is on its way', async () => {
    const { release, reply } = holdReplies()
    composer(reply(IMAGE))
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    expect(await screen.findByText('Envoi du fichier…')).toHaveAttribute('role', 'status')
    release()
    await screen.findByRole('list', { name: 'Documents joints' })
    expect(screen.queryByText('Envoi du fichier…')).toBeNull()
  })

  it('warns when the chosen model does not read images', async () => {
    composer()
    const field = await screen.findByLabelText('Votre message')
    fireEvent.paste(field, { clipboardData: { files: [shot()] } })
    await screen.findByRole('list', { name: 'Documents joints' })
    expect(screen.queryByRole('note')).toBeNull()
    await userEvent.selectOptions(screen.getByLabelText('Modèle'), 'ant/deep')
    expect(screen.getByRole('note')).toHaveTextContent('« Approfondi » ne lit pas les images')
    await userEvent.click(screen.getByRole('button', { name: `Retirer ${IMAGE.name}` }))
    expect(screen.queryByRole('note')).toBeNull()
  })

  it('shows a sent image in the conversation', async () => {
    stubApi({
      'GET /api/v1/assistant/models': () => ({ body: VISION }),
      [`GET /api/v1/chats/${CHAT.id}`]: () => ({
        body: {
          chat: CHAT,
          messages: [
            makeMessage(1, {
              content: 'Mes dépenses',
              documents: [
                { id: IMAGE.id, name: 'dépenses.png', image: true },
                { id: 'p'.repeat(32), name: 'offre.pdf', image: false },
              ],
            }),
          ],
        },
      }),
    })
    page()
    const img = await screen.findByRole('img', { name: 'dépenses.png' })
    expect(img).toHaveAttribute('src', `/api/v1/documents/${IMAGE.id}/file`)
    expect(img.closest('a')).toHaveAttribute('title', 'Télécharger dépenses.png')
    expect(screen.getByText('offre.pdf')).toBeInTheDocument()
  })
})
