import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter, Route, Routes, useLocation, type InitialEntry } from 'react-router'
import { vi } from 'vitest'
import type {
  Agent,
  ChatMessage,
  DocumentOut,
  Environs,
  Favorite,
  ListingCard,
  SearchPage,
} from '../api/client'

/** Renders `ui` at `path` with a fresh query cache (no retries, no sharing between tests). */
export function renderPage(
  ui: ReactElement,
  {
    path = '/',
    route = '*',
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  }: {
    /** With its `state` for a page that reads what the link handed it. */
    path?: InitialEntry
    route?: string
    client?: QueryClient
  } = {},
) {
  const location: { current: string; state: unknown } = { current: '', state: null }
  function Spy() {
    const loc = useLocation()
    location.current = loc.pathname + loc.search
    location.state = loc.state
    return null
  }
  const utils = render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={route} element={ui} />
          <Route path="*" element={null} />
        </Routes>
        <Spy />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return { ...utils, location, client }
}

export function makeCard(id: string, extra: Partial<ListingCard> = {}): ListingCard {
  return {
    id,
    site: 'leboncoin',
    kind: 'for_sale',
    title: `Appartement ${id}`,
    url: `https://www.leboncoin.fr/ad/ventes_immobilieres/${id}`,
    price: 250000,
    price_per_sqm: 4000,
    surface: 62.5,
    rooms: 3,
    property_type: 'apartment',
    dpe: 'C',
    seller_kind: 'private',
    city: 'La Ciotat',
    zipcode: '13600',
    lat: 43.17,
    lng: 5.6,
    images: [],
    excerpt: 'Bel appartement vue mer.',
    is_new: false,
    market: null,
    ...extra,
  }
}

/** A favourite as the server lists it: kept, and nothing written on it yet. */
export function makeFavorite(id: string, extra: Partial<Favorite> = {}): Favorite {
  return {
    id,
    title: `Appartement ${id}`,
    price: 250000,
    kind: 'for_sale',
    city: 'La Ciotat',
    image: null,
    stage: 'to_review',
    note: '',
    visit_at: null,
    offer_amount: null,
    ...extra,
  }
}

/** The « Environs » of an ad: one line per risk family, a few places. */
export function makeEnvirons(id: string, extra: Partial<Environs> = {}): Environs {
  const place = (key: string, label: string, radius_m: number, nearest: [string, number][]) => ({
    key,
    label,
    radius_m,
    count: nearest.length,
    nearest: nearest.map(([name, distance_m]) => ({ name, distance_m })),
  })
  return {
    listing_id: id,
    location: { lat: 43.17, lng: 5.6, insee_code: '13028', city: 'La Ciotat', blurred: true },
    risks: [
      {
        kind: 'rga',
        label: 'Retrait-gonflement des argiles',
        scope: 'point',
        status: 'high',
        level: 'Exposition forte',
        count: null,
        details: [],
        error: null,
      },
      {
        kind: 'azi',
        label: 'Atlas des zones inondables',
        scope: 'commune',
        status: 'none',
        level: null,
        count: 0,
        details: [],
        error: null,
      },
      {
        kind: 'catnat',
        label: 'Arrêtés de catastrophe naturelle',
        scope: 'commune',
        status: 'high',
        level: '13 arrêtés, le dernier pour un événement de 2019',
        count: 13,
        details: ['Inondations et/ou Coulées de Boue (23/10/2019)'],
        error: null,
      },
      {
        kind: 'radon',
        label: 'Potentiel radon',
        scope: 'commune',
        status: 'error',
        level: null,
        count: null,
        details: [],
        error: 'timeout after 12s',
      },
    ],
    transports: [
      place('rail_station', 'Gare', 3000, [['Gare de La Ciotat', 2400]]),
      place('bus_stop', 'Arrêt de bus', 500, [
        ['Guérin Mairie', 152],
        ['Kennedy', 410],
      ]),
      place('metro_station', 'Métro', 1000, []),
    ],
    schools: [
      place('primary_school', 'École primaire ou élémentaire', 1500, [['École Jean Jaurès', 380]]),
      place('high_school', 'Lycée', 3000, [['Lycée Lumière', 1250]]),
    ],
    health: [place('pharmacy', 'Pharmacie', 1000, [['Pharmacie Jouve', 300]])],
    shops: [place('bakery', 'Boulangerie', 1000, [])],
    sources: [
      { name: 'rga', ok: true, error: null },
      { name: 'radon', ok: false, error: 'timeout after 12s' },
      { name: 'places', ok: true, error: null },
    ],
    notes: ['La position d’une annonce est floutée par le site.'],
    ...extra,
  }
}

export function makePage(listings: ListingCard[], extra: Partial<SearchPage> = {}): SearchPage {
  return {
    total: listings.length,
    page: 1,
    page_size: 20,
    listings,
    median_price: null,
    median_ppsqm: null,
    unread_sales: 0,
    ...extra,
  }
}

type Reply = {
  status?: number
  body?: unknown
  sse?: [string, unknown][]
  /** The connection drops after the `sse` events, as through a proxy that gives up. */
  cut?: boolean
  /** A stream the test writes as it goes (`liveStream`). */
  stream?: ReadableStream<Uint8Array>
}
type Handler = (url: URL, request: Request) => Reply | Promise<Reply>

export function makeAgent(id: string, extra: Partial<Agent> = {}): Agent {
  return {
    id: id.padEnd(32, '0'),
    name: `Agent ${id}`,
    initials: 'AG',
    color: '#1f7a6f',
    description: `Description ${id}`,
    instructions: '',
    tools: ['search_cache'],
    model: null,
    system: true,
    consults: false,
    examples: [],
    created_at: 1,
    ...extra,
  }
}

export function makeDocument(id: string, extra: Partial<DocumentOut> = {}): DocumentOut {
  return {
    id: id.padEnd(32, '0'),
    name: `${id}.pdf`,
    size: 120_000,
    pages: 4,
    chars: 9000,
    truncated: false,
    error: null,
    created_at: 1_700_000_000,
    media_type: 'application/pdf',
    memory: false,
    chat_only: false,
    category: 'autre',
    note: '',
    ...extra,
  }
}

/**
 * A stored chat message, whole as the API sends it: no tool, block or document,
 * not stopped. Typed, so a test cannot hand the page a message the API never sends.
 */
export function makeMessage(id: number, extra: Partial<ChatMessage> = {}): ChatMessage {
  return {
    id,
    role: 'user',
    content: '',
    tools: [],
    blocks: [],
    documents: [],
    stopped: false,
    created_at: id,
    ...extra,
  }
}

export const ME = {
  id: 'u1',
  email: 'moi@exemple.fr',
  name: 'Camille',
  is_admin: false,
  csrf_token: 'csrf-1',
  plan: {
    subscriber: true,
    price_eur: 5,
    free_questions: 3,
    month_questions: 30,
    offer_listing_id: null as string | null,
  },
}

/** The same person on a free account. */
export const FREE_ME = { ...ME, plan: { ...ME.plan, subscriber: false } }

export const MONTH = {
  spent_usd: 0.5,
  tokens: 12_000,
  limit_usd: 5,
  limit_tokens: 2_000_000,
  percent: 10,
  resets_at: 1_798_761_600,
  questions: 3,
  limit_questions: 30,
  once: false,
}

/** A free account's: `asked` of its 3 questions. */
export const freeMonth = (asked: number) => ({
  ...MONTH,
  questions: asked,
  limit_questions: 3,
  once: true,
  percent: Math.round((1000 * asked) / 3) / 10,
})

/** A signed-in user with no personal data yet — overridden per test. */
const DEFAULTS: Record<string, Handler> = {
  'GET /api/v1/me': () => ({ body: ME }),
  'GET /api/v1/me/favorites': () => ({ body: [] }),
  'GET /api/v1/me/recent': () => ({ body: [] }),
  'GET /api/v1/me/searches': () => ({ body: [] }),
  'GET /api/v1/agents': () => ({ body: [] }),
  'GET /api/v1/documents': () => ({ body: [] }),
  'GET /api/v1/notifications': () => ({ body: { unread: 0, items: [] } }),
  'GET /api/v1/me/month': () => ({ body: MONTH }),
  'GET /api/v1/me/profile': () => ({ body: { text: '', updated_at: null } }),
  'PUT /api/v1/me/recent/*': () => ({ status: 204 }),
}

function find(routes: Record<string, Handler>, method: string, path: string): Handler | undefined {
  for (const key of [`${method} ${path}`, path]) if (routes[key]) return routes[key]
  for (const [key, handler] of Object.entries(routes)) {
    const [m, p] = key.includes(' ') ? key.split(' ') : [null, key]
    if ((m === null || m === method) && p?.endsWith('*') && path.startsWith(p.slice(0, -1)))
      return handler
  }
  return undefined
}

/**
 * Stubs `fetch` with a router: keys are « METHOD /path », « /path » (any
 * method) or a trailing `*` prefix. Returns the spy to inspect calls.
 */
export function stubApi(routes: Record<string, Handler> = {}) {
  const all = { ...DEFAULTS, ...routes }
  const spy = vi.fn(async (input: Request | string, init?: RequestInit) => {
    const request = typeof input === 'string' ? new Request(input, init) : input
    if (init?.body instanceof FormData) {
      // A multipart body is handed back as sent. Re-parsing it goes through
      // Node's undici, which builds the parts with the global `File` (jsdom's
      // here) and, since Node 24, rejects them: "webidl.is.File" fails.
      const form = init.body
      Object.defineProperty(request, 'formData', { value: () => Promise.resolve(form) })
    }
    const url = new URL(request.url)
    const handler =
      find(routes, request.method, url.pathname) ?? find(all, request.method, url.pathname)
    const {
      status = 200,
      body,
      sse,
      cut,
      stream,
    } = handler ? await handler(url, request) : { status: 404, body: { detail: 'not found' } }
    if (stream) {
      return new Response(stream, { status, headers: { 'Content-Type': 'text/event-stream' } })
    }
    if (sse) {
      // A server-sent-event stream: `[event, data]` pairs, sent as one body.
      const text = sse.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join('')
      const headers = { 'Content-Type': 'text/event-stream' }
      if (!cut) return new Response(text, { status, headers })
      const stream = new ReadableStream<Uint8Array>({
        start(c) {
          c.enqueue(new TextEncoder().encode(text))
          c.error(new TypeError('network error'))
        },
      })
      return new Response(stream, { status, headers })
    }
    const payload = status === 204 ? null : JSON.stringify(body ?? null)
    return new Response(payload, { status, headers: { 'Content-Type': 'application/json' } })
  })
  vi.stubGlobal('fetch', spy)
  return spy
}

/**
 * Holds replies until `release()`: a request answered with `reply(body)` stays
 * pending, as on a slow or offline link, so the loading state can be checked.
 */
export function holdReplies() {
  let open: () => void = () => {}
  const held = new Promise<void>((resolve) => {
    open = () => resolve()
  })
  return {
    release: () => open(),
    reply: (body: unknown) => async () => {
      await held
      return { body }
    },
  }
}

/** An SSE answer written by the test as it goes: `say` events, then `end` or `drop` it. */
export function liveStream() {
  let out!: ReadableStreamDefaultController<Uint8Array>
  const left = vi.fn()
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      out = c
    },
    cancel: left,
  })
  const write = (text: string) => out.enqueue(new TextEncoder().encode(text))
  return {
    stream,
    /** Called once the page closes the connection. */
    left,
    say: (event: string, data: unknown) =>
      write(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`),
    ping: () => write(': ping\n\n'),
    end: () => out.close(),
    drop: () => out.error(new TypeError('network error')),
  }
}

/** The requests the app sent, as `METHOD /path?query`. */
export function sent(spy: ReturnType<typeof stubApi>): string[] {
  return spy.mock.calls.map(([req, init]) => {
    const r = typeof req === 'string' ? new Request(req, init) : req
    const u = new URL(r.url)
    return `${r.method} ${u.pathname}${u.search}`
  })
}
