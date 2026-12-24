import { queryOptions, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { readSse, SILENCE_MS } from '../lib/sse'
import {
  ApiError,
  api,
  done,
  getCsrfToken,
  isRefusal,
  unwrap,
  type Chat,
  type ChatDetail,
  type Consulted,
  type SavedListing,
  type SavedSearch,
  type SearchCriteria,
} from './client'
import type { components } from './schema'

export function useModels() {
  return useQuery({
    queryKey: ['models'],
    queryFn: () => unwrap(api.GET('/api/v1/assistant/models')),
    staleTime: 5 * 60_000,
  })
}

/** While an answer is being written somewhere, the list looks again now and then. */
export function useChats() {
  return useQuery({
    queryKey: ['chats'],
    queryFn: () => unwrap(api.GET('/api/v1/chats')),
    refetchInterval: (q) => (q.state.data?.some((c) => c.pending) ? 5_000 : false),
  })
}

/** The stored conversation, and whether an answer is being written in it. */
export const chatQuery = (id: string) =>
  queryOptions({
    queryKey: ['chat', id],
    // The first GET can precede the first message. On return the server may
    // already be writing an answer, even when our cached conversation is empty.
    staleTime: 0,
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/chats/{chat_id}', { params: { path: { chat_id: id } }, signal })),
  })

export function useChat(id: string | undefined) {
  const client = useQueryClient()
  return useQuery({
    // Stryker disable next-line StringLiteral: nothing is asked without an id
    ...chatQuery(id ?? ''),
    enabled: !!id,
    refetchInterval: ({ state }) => {
      // Never loaded, the site out of reach: it shows as soon as it answers again.
      if (!state.data && !isRefusal(state.error)) return 5_000
      // An answer this page does not stream (a worker writes it): look until it is there.
      const live = client.getQueryData<{ error: string | null } | null>(['chat-stream', id])
      if (state.data?.pending && live?.error !== null) return 3_000
      return undefined
    },
  })
}

/** Stops the answer being written; what it already said stays in the conversation. */
export function useStopAnswer(chatId: string | undefined) {
  const client = useQueryClient()
  return useMutation({
    // A 409 means it had already ended: the refetch below shows how.
    mutationFn: () =>
      api.POST('/api/v1/chats/{chat_id}/stop', { params: { path: { chat_id: chatId ?? '' } } }),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ['chat', chatId] })
      void client.invalidateQueries({ queryKey: ['chats'] })
    },
  })
}

/** Its argument: an agent, nothing for the general agent (the server's default), or
 * `null` for the assistant alone, which has every tool and asks no specialist. */
export function useCreateChat() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (agentId?: string | null) =>
      // Undefined, JSON leaves it out: the server then picks the general agent.
      unwrap(api.POST('/api/v1/chats', { body: { agent_id: agentId } })),
    onSuccess: () => void client.invalidateQueries({ queryKey: ['chats'] }),
  })
}

/** Deletes a conversation for good; its row goes at once, without waiting for the list. */
export function useDeleteChat(onDeleted: (id: string) => void) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (id: string) =>
      done(api.DELETE('/api/v1/chats/{chat_id}', { params: { path: { chat_id: id } } })),
    onSuccess: (_, id) => {
      onDeleted(id)
      // Stryker disable next-line OptionalChaining: the bin is on a row of this list, so the list is loaded
      client.setQueryData<Chat[]>(['chats'], (old) => old?.filter((c) => c.id !== id))
    },
    onError: () => window.alert('Suppression impossible. Réessayez.'),
    // After a failure too: the conversation may be gone already, deleted from another tab.
    onSettled: () => void client.invalidateQueries({ queryKey: ['chats'] }),
  })
}

export function useListingCards(ids: string[]) {
  return useQuery({
    queryKey: ['cards', ids],
    enabled: ids.length > 0,
    queryFn: () => unwrap(api.GET('/api/v1/listings/cards', { params: { query: { ids } } })),
    staleTime: 60_000,
  })
}

export type StreamEvent =
  | { event: 'token'; data: { text: string } }
  | {
      event: 'tool_start'
      data: {
        id: string
        name: string
        arguments: Record<string, unknown>
        /** Whom a consultation asks, before they answer. */
        consulted?: Omit<Consulted, 'ok' | 'tools'>[]
      }
    }
  | {
      event: 'tool_end'
      data: {
        id: string
        name: string
        ok: boolean
        duration_ms: number
        preview: string
        consulted?: Consulted[]
      }
    }
  | { event: 'ui_block'; data: UiBlock }
  | { event: 'usage'; data: { input_tokens: number; output_tokens: number } }
  | { event: 'done'; data: { text: string } }
  | { event: 'error'; data: { message: string } }
  | { event: 'stopped'; data: Record<string, never> }
  | { event: 'turn'; data: TurnSoFar }

/** What an answer already said, sent first to a page that comes back to it. */
export interface TurnSoFar {
  question: string
  /** Epoch seconds. */
  started_at: number
  /** Messages shown in the conversation before the question. */
  baseline: number
  events: StreamEvent[]
}

export interface ListingsBlock {
  type: 'listings'
  title: string
  subtitle?: string
  listing_ids: string[]
  filters?: Record<string, unknown>
  total?: number
}

/** One line of a chart: a value per label of `x`, `null` where there is none. */
export interface ChartSeries {
  name: string
  values: (number | null)[]
  /** Sales behind each value, for the DVF price chart. */
  n?: number[]
}

/** A chart in the answer: the site's DVF price chart (`present_price_chart`)
 * or the model's own figures (`present_chart`). Several views share one axis:
 * « Ville » and « Communes voisines » are two of them. */
export interface ChartBlock {
  type: 'chart'
  kind: 'line' | 'bar'
  title: string
  subtitle?: string
  unit?: string
  /** What the values are, above the plot (« Prix médian au m², par trimestre »). */
  measure?: string
  x: string[]
  views: { label: string; series: ChartSeries[] }[]
  source?: string
  caveat?: string
}

/** One property of a cash-flow card, as `tools.cashflow` computed it (euros). */
export interface CashflowItem {
  label: string
  listing_id: string | null
  price: number
  rent_note?: string
  monthly: {
    /** Excluding charges: those a rent included are taken out (`rent_charges`). */
    rent: number
    rent_charges?: number
    rent_collected: number
    owner_costs: number
    loan_payment: number
    cashflow_before_tax: number
    income_tax: number
    cashflow_after_tax: number
  }
  annual: { cashflow_before_tax: number; cashflow_after_tax: number; income_tax: number }
  owner_costs_detail: {
    property_tax: number
    co_ownership: number
    insurance: number
    management: number
    maintenance: number
  }
  loan: { amount: number; monthly_payment: number; rate_pct: number; years: number }
  yields: { gross_pct: number; net_pct: number; net_after_tax_pct: number }
  /** The four tax regimes on the same figures; absent from cards stored before. */
  regimes?: CashflowRegime[]
  /** Works at purchase, when there are some. */
  works?: CashflowWorks
  /** What the ad says that the sums leave out or contradict: works, a shop, a count of dwellings. */
  checks?: string[]
  /** The same in a few words each (« devis de toiture »), all the card shows of them at first. */
  to_check?: string[]
  /** What was read in the ad, each fact with the passage that proves it. */
  said?: { what: string; quote: string }[]
  /** The rent lot by lot, when the property is let in lots (a building, a flat and its garage). */
  lots?: CashflowLot[]
  /** The commune's taxe foncière, used when the model gave the commune and no tax. */
  property_tax_estimate?: { commune: string; insee: string; year: number } | null
  /** What only this property assumed; the shared lines are the block's. */
  assumptions: string[]
  warnings: string[]
  tax_regime?: string
  /** The state the rent given stands for; `null` when unknown, absent from cards stored before. */
  furnished?: boolean | null
  /** The gap the other state's rent was moved by; `null` when the state is unknown. */
  furnished_premium?: CashflowPremium | null
  /** The figures the model gave for this property; absent from cards stored
   * before they were kept, which can then only be shown. */
  inputs?: CashflowInputs
  /** Every figure the sums ran on, the defaults included. */
  figures?: Partial<
    Record<Exclude<keyof CashflowFigures, 'lots'>, number | string | boolean | null>
  > & { lots?: CashflowLot[] | null }
  /** The person's own figures, when they changed the assistant's on the card… */
  edited?: CashflowFigures
  /** …and what changed, in words (« loyer 650 €/mois (au lieu de 700 €/mois) »). */
  changes?: string[]
}

/** What a furnished home rents for over the same one empty, and who says so. */
export interface CashflowPremium {
  pct: number
  /** Measured in the commune, the national average, or given with the figures. */
  origin: 'local' | 'national' | 'given'
  source: string
  source_url: string | null
  note: string | null
}

/** Works paid at purchase (renovation, DPE): by the loan or the down payment,
 * and what the chosen regime does with them the first year. */
export interface CashflowWorks {
  cost: number
  financed: boolean
  /** deducted (location nue au réel), depreciated (LMNP réel), none (micro). */
  tax: 'deducted' | 'depreciated' | 'none'
}

/** One rented lot of a property and where its rent comes from (euros a month). */
export interface CashflowLot {
  kind: 'logement' | 'garage' | 'local' | 'autre'
  label: string
  /** Excluding charges. */
  rent_monthly: number
  /** Recoverable charges the tenant pays on top: never an income. */
  charges_monthly: number
  /** Read in the ad (its `quote` checked by the site), estimated, or given by the person. */
  source: 'annonce' | 'estime' | 'utilisateur'
  quote: string | null
}

/** One property's figures, as the card's form and the API take them: a figure
 * left out gets the calculator's stated default. */
export type CashflowFigures = components['schemas']['CashflowFigures']
/** A lot as the person gives it: where its rent comes from is the server's to say. */
export type CashflowLotFigures = components['schemas']['CashflowLot']
/** The figures the model gave: its lots also say where each rent comes from. */
export type CashflowInputs = Omit<CashflowFigures, 'lots'> & {
  lots?: (CashflowLotFigures & { source?: string; quote?: string | null })[] | null
}

/** One tax regime of a property, side by side with the others (euros a month). */
export interface CashflowRegime {
  regime: string
  /** « nu micro », « LMNP réel » */
  short: string
  label: string
  chosen: boolean
  /** A micro regime over its ceiling cannot be chosen. */
  available: boolean
  income_tax: number
  cashflow_after_tax: number
  /** The rent this regime was computed on; absent from cards stored before. */
  rent_monthly?: number
  /** Not the rent given: moved by the premium, for a home let in the other state. */
  rent_adjusted?: boolean
}

/** The cash-flow of one or more rentals, computed by the site (`present_cashflow`). */
export interface CashflowBlock {
  type: 'cashflow'
  title: string
  subtitle?: string
  /** « location nue, micro-foncier (abattement 30 %) » */
  regime: string
  items: CashflowItem[]
  assumptions: string[]
  warnings: string[]
  /** The loan and tax terms the model gave for the whole card. */
  terms?: Partial<CashflowFigures>
  /** Where the card is stored, set by the page (`Messages`): a card still
   * being streamed has none, and cannot be changed yet. */
  place?: CardPlace
}

/** A card of a stored answer: the message, and the card's rank among its cards. */
export interface CardPlace {
  message: number
  index: number
}

const CARD_ITEM = '/api/v1/chats/{chat_id}/messages/{message_id}/blocks/{index}/items/{item}'

/**
 * Sets one property's figures on a stored cash-flow card, or with `null` goes
 * back to the assistant's: the server computes the whole card again, keeps
 * it (the assistant reads it at the next turn) and sends it back.
 */
export async function saveCashflowFigures(
  chatId: string,
  place: CardPlace,
  item: number,
  figures: CashflowFigures | null,
): Promise<CashflowBlock> {
  const params = {
    path: { chat_id: chatId, message_id: place.message, index: place.index, item },
  }
  const call = figures
    ? api.PUT(CARD_ITEM, { params, body: figures })
    : api.DELETE(CARD_ITEM, { params })
  return (await unwrap(call)) as unknown as CashflowBlock
}

/** Puts a card the server sent back in the conversation already loaded. */
export function useStoreCard(chatId: string) {
  const client = useQueryClient()
  return (place: CardPlace, block: CashflowBlock) =>
    client.setQueryData<ChatDetail>(['chat', chatId], (old) =>
      old
        ? {
            ...old,
            messages: old.messages.map((m) =>
              m.id === place.message
                ? {
                    ...m,
                    blocks: m.blocks.map((b, i) =>
                      i === place.index ? (block as unknown as typeof b) : b,
                    ),
                  }
                : m,
            ),
          }
        : old,
    )
}

/** A criterion of the search form; `place` comes with its radius (`radius_km`). */
export type SearchField =
  | 'transaction'
  | 'property_type'
  | 'place'
  | 'budget_max'
  | 'surface_min'
  | 'rooms_min'
  | 'furnished'
  | 'goal'
  | 'notes'

/** A search form the person fills in (`present_search_form`): the criteria
 * missing from their request, what they already said prefilled. */
export interface SearchFormBlock {
  type: 'search_form'
  title: string
  subtitle?: string
  fields: SearchField[]
  values: SearchCriteria
}

export type AlertState = Pick<SavedSearch, 'alert_new' | 'alert_price_drop' | 'alert_email'>

/**
 * What the assistant did on the person's account when asked, or (`done` false)
 * what it proposes and only their click does (`assistant/actions.py`).
 */
export type ActionBlock = { type: 'action'; done: boolean } & (
  | { action: 'add_favorite' | 'remove_favorite'; listing: SavedListing }
  | {
      action: 'save_search'
      /** `id`: null while it is only proposed. */
      search: { id: string | null; name: string; query: string }
      after: AlertState
    }
  | {
      action: 'set_alerts'
      search: { id: string; name: string; query: string }
      before: AlertState
      after: AlertState
    }
)

/** Two to four ads side by side (`compare_listings`): their figures are read again, not stored. */
export interface ComparisonBlock {
  type: 'comparison'
  kind: 'for_sale' | 'for_rent'
  listing_ids: string[]
}

export type UiBlock =
  ListingsBlock | ChartBlock | CashflowBlock | SearchFormBlock | ActionBlock | ComparisonBlock

export interface MessageBody {
  text: string
  model?: string | null
  document_ids?: string[]
  council_model?: string
  /** Sent from the search form: `text` says it for people, this for the model. */
  search_form?: SearchCriteria
}

type OnEvent = (e: StreamEvent) => void

/** POST a message and hand each SSE event to `onEvent` as it arrives. */
export function streamMessage(
  chatId: string,
  body: MessageBody,
  onEvent: OnEvent,
  signal?: AbortSignal,
): Promise<boolean> {
  const headers = { 'Content-Type': 'application/json', 'X-CSRF-Token': getCsrfToken() }
  return follow(
    chatId,
    'messages',
    { method: 'POST', headers, body: JSON.stringify(body) },
    onEvent,
    signal,
  )
}

/** Follows the answer being written, from its first word (a `turn` event). False when
 * this server writes none here: over, or written by the worker. */
export function followAnswer(
  chatId: string,
  onEvent: OnEvent,
  signal?: AbortSignal,
): Promise<boolean> {
  return follow(chatId, 'stream', {}, onEvent, signal)
}

async function follow(
  chatId: string,
  path: string,
  init: RequestInit,
  onEvent: OnEvent,
  signal?: AbortSignal,
): Promise<boolean> {
  const url = `${window.location.origin}/api/v1/chats/${encodeURIComponent(chatId)}/${path}`
  // The server answers at once, before the first word: later than this, the request is lost.
  const link = new AbortController()
  const leave = () => link.abort()
  signal?.addEventListener('abort', leave)
  const late = setTimeout(leave, SILENCE_MS)
  try {
    const resp = await globalThis.fetch(url, {
      ...init,
      credentials: 'same-origin',
      signal: link.signal,
    })
    clearTimeout(late)
    if (resp.status === 204) return false
    if (!resp.ok || !resp.body) {
      const body = (await resp.json().catch(() => null)) as { detail?: unknown } | null
      const msg = typeof body?.detail === 'string' ? body.detail : `Erreur ${resp.status}`
      throw new ApiError(resp.status, msg)
    }
    for await (const ev of readSse(resp.body)) onEvent(ev as StreamEvent)
    return true
  } finally {
    clearTimeout(late)
    signal?.removeEventListener('abort', leave)
  }
}
