import { skipToken, useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { accountChanged } from '../../api/account'
import {
  chatQuery,
  followAnswer,
  streamMessage,
  type StreamEvent,
  type TurnSoFar,
  type UiBlock,
} from '../../api/chats'
import {
  ApiError,
  isRefusal,
  type ChatDetail,
  type DocumentRef,
  type PendingAnswer,
  type SearchCriteria,
} from '../../api/client'
import type { ConsultedAgent } from './ConsultedAgents'

export interface LiveTool {
  id: string
  name: string
  ok?: boolean
  duration_ms?: number
  consulted?: ConsultedAgent[]
}

/** The answer being written: drawn until the stored version replaces it. */
export interface LiveAnswer {
  question: string
  documents: DocumentRef[]
  /** The criteria, when the question was sent from a search form. */
  form?: SearchCriteria
  /** Stored messages when it was sent: more than that = the question is stored. */
  baseline: number
  /** The stream ended: the refetch that follows carries the stored answer. */
  finished: boolean
  /** The connection dropped: the answer goes on on the server, the page gets back to it. */
  lost: boolean
  /** When it was sent, in epoch seconds: the thinking time counts from there. */
  started: number
  text: string
  tools: LiveTool[]
  blocks: UiBlock[]
  error: string | null
}

const EMPTY = (
  question: string,
  documents: DocumentRef[],
  baseline: number,
  form?: SearchCriteria,
): LiveAnswer => ({
  question,
  documents,
  form,
  baseline,
  finished: false,
  lost: false,
  started: Date.now() / 1000,
  text: '',
  tools: [],
  blocks: [],
  error: null,
})

export function reduce(live: LiveAnswer, e: StreamEvent): LiveAnswer {
  switch (e.event) {
    case 'token':
      return { ...live, text: live.text + e.data.text }
    case 'tool_start':
      return {
        ...live,
        // What the model writes after the tool starts a new paragraph, as in
        // the stored answer (`joinAnswers`): not glued to the sentence before.
        text: live.text && !live.text.endsWith('\n\n') ? `${live.text}\n\n` : live.text,
        tools: [...live.tools, { id: e.data.id, name: e.data.name, consulted: e.data.consulted }],
      }
    case 'tool_end':
      return {
        ...live,
        tools: live.tools.map((t) =>
          t.id === e.data.id
            ? // A consultation refused after all names nobody: whom it was to ask goes away.
              { ...t, ok: e.data.ok, duration_ms: e.data.duration_ms, consulted: e.data.consulted }
            : t,
        ),
      }
    case 'ui_block':
      return { ...live, blocks: [...live.blocks, e.data] }
    case 'error':
      return { ...live, error: e.data.message }
    default:
      return live
  }
}

/** The events after which an answer says nothing more. */
const LAST = new Set<StreamEvent['event']>(['done', 'error', 'stopped'])

/** The answer as the server tells it from its first word, to a page that comes back. */
function catchUp(turn: TurnSoFar, known: LiveAnswer | null): LiveAnswer {
  const start = known
    ? { ...known, finished: false, lost: false, text: '', tools: [], blocks: [] }
    : { ...EMPTY(turn.question, [], turn.baseline), started: turn.started_at }
  return turn.events.reduce(reduce, start)
}

export const NOT_SENT = 'Connexion coupée : votre message n’est pas parti. Renvoyez-le.'

/** Before trying again: longer each time, and at once when the network comes back. */
function pause(tries: number): Promise<void> {
  return new Promise((resolve) => {
    const go = () => {
      clearTimeout(timer)
      window.removeEventListener('online', go)
      resolve()
    }
    const timer = setTimeout(go, Math.min(500 * 2 ** tries, 10_000))
    window.addEventListener('online', go)
  })
}

type Connect = (onEvent: (e: StreamEvent) => void, signal: AbortSignal) => Promise<boolean>

/**
 * Follows one answer to its end, whatever happens to the connection: the answer is
 * written on the server (`turns.py`), so a stream that drops, falls silent or closes
 * before its last word is opened again, and the server tells the answer from the start.
 * Then the stored conversation is read, until it is, and takes over from the live copy.
 *
 * `asked`: the question this page sends (`connect` posts it). Null when it only comes
 * back to an answer being written, until `gone`: nothing is drawn before the server
 * tells what it said, and nothing happens if it has none to tell.
 */
async function track(
  client: QueryClient,
  chatId: string,
  connect: Connect,
  onBlock: (block: UiBlock) => void,
  asked: LiveAnswer | null,
  gone?: AbortSignal,
): Promise<void> {
  const key = ['chat-stream', chatId]
  const controller = new AbortController()
  let current = asked
  // A late event must never restore data cleared on logout, or replace a new turn.
  const active = () =>
    // Stryker disable next-line OptionalChaining: `gone` always comes with a null `asked`
    current ? client.getQueryData(key) === current : !gone?.aborted && !client.getQueryData(key)
  const publish = (next: LiveAnswer) => {
    current = next
    client.setQueryData(key, current)
  }
  gone?.addEventListener('abort', () => {
    if (!current) controller.abort()
  })
  if (current) publish(current)

  let tries = 0
  let over = false
  let failed: unknown = null // why the first connection broke
  const onEvent = (e: StreamEvent) => {
    if (!active()) return controller.abort()
    // A page that opens on an answer has its cards from the start: none is news to it.
    const known = current ? current.blocks.length : Infinity
    const next = e.event === 'turn' ? catchUp(e.data, current) : current && reduce(current, e)
    if (!next) return
    publish(next)
    tries = 0
    over ||= (e.event === 'turn' ? e.data.events : [e]).some((x) => LAST.has(x.event))
    for (const block of next.blocks.slice(known)) {
      // Wherever the person is by now, the page shows the new favourite or alert.
      if (block.type === 'action') accountChanged(client)
      onBlock(block)
    }
  }

  for (;;) {
    try {
      const followed = await connect(onEvent, controller.signal)
      if (over || !followed) break
    } catch (err) {
      if (isRefusal(err)) {
        // Only the question itself is refused: one already asked goes on without us.
        if (current && !failed) publish({ ...current, error: err.message })
        break
      }
      failed ??= err
    }
    if (!active()) return
    // Stryker disable next-line StringLiteral: only that there is one is ever looked at
    failed ??= new Error('closed early')
    if (current) publish({ ...current, lost: true })
    await pause(tries++)
    if (!active()) return
    connect = (on, signal) => followAnswer(chatId, on, signal)
  }
  // Nothing to follow, and nothing drawn: the page goes on reading the conversation.
  if (!current || !active()) return
  publish({ ...current, finished: true, lost: false })

  // Kept on the page until the stored conversation is really read: dropped before, an
  // answer whose refetch failed vanished from the page.
  let stored: ChatDetail | null = null
  for (let n = 0; !stored; n++) {
    // On a new conversation the page's first fetch can still be in flight, started
    // before the answer was stored: it would be reused, and the answer would vanish.
    await client.cancelQueries({ queryKey: ['chat', chatId] })
    try {
      stored = await client.fetchQuery(chatQuery(chatId))
    } catch (err) {
      if (isRefusal(err)) break
      await pause(n)
    }
    if (!active()) return
  }
  void client.invalidateQueries({ queryKey: ['chats'] })
  void client.invalidateQueries({ queryKey: ['me', 'month'] })
  // The assistant may have written your profile or kept a document, when
  // asked (`update_profile`, `keep_document`): no fetch unless they are shown.
  void client.invalidateQueries({ queryKey: ['me', 'profile'] })
  void client.invalidateQueries({ queryKey: ['documents'] })
  // Once the question is stored, the conversation tells everything: the answer, that it
  // is still being written, or why there is none (`failure`). A question that never got
  // there stays on the page, and says so.
  const { baseline, question } = current
  const arrived = !!stored?.messages.slice(baseline).some((m) => m.content === question)
  if (!arrived && !current.error && failed) {
    publish({ ...current, error: failed instanceof ApiError ? failed.message : NOT_SENT })
  } else if (arrived || !current.error) client.setQueryData(key, null)
}

/**
 * Sends a message and follows its answer; comes back to one being written (`pending`)
 * when the page opens on it. When the answer ends — whole, failed or stopped — the
 * stored conversation is the truth, and the live copy is dropped.
 */
export function useChatStream(
  chatId: string | undefined,
  onBlock?: (block: UiBlock) => void,
  pending?: PendingAnswer | null,
) {
  const client = useQueryClient()
  // One in-memory stream per conversation. Leaving the page unsubscribes its
  // view, not the reader. Signing out clears it with the other user data.
  const { data: live = null } = useQuery<LiveAnswer | null>({
    queryKey: ['chat-stream', chatId],
    queryFn: skipToken,
    structuralSharing: false,
  })
  // Only the visible conversation may open a side panel.
  const page = useRef<{ chatId?: string; onBlock?: typeof onBlock } | null>(null)
  useEffect(() => {
    page.current = { chatId, onBlock }
    return () => {
      page.current = null
    }
  })
  useEffect(
    () => () => {
      if (client.getQueryData(['chat-stream', chatId])) {
        void client.invalidateQueries({ queryKey: ['chats'] })
      }
    },
    [chatId, client],
  )
  const show = useCallback(
    (block: UiBlock) => {
      if (page.current && page.current.chatId === chatId) page.current.onBlock?.(block)
    },
    [chatId],
  )

  // The page was reloaded, or opened elsewhere, while an answer is being written.
  const since = pending?.created_at
  const idle = live === null
  useEffect(() => {
    if (!chatId || since === undefined || !idle) return
    const leaving = new AbortController()
    const join: Connect = (on, signal) => followAnswer(chatId, on, signal)
    void track(client, chatId, join, show, null, leaving.signal)
    return () => leaving.abort()
  }, [chatId, client, idle, show, since])

  const send = useCallback(
    async (
      text: string,
      model?: string | null,
      documents: DocumentRef[] = [],
      baseline = 0,
      // Undefined: the conversation keeps the specialists' model it already has.
      council?: string,
      // Sent from a search form: its criteria, with `text` as their line.
      form?: SearchCriteria,
    ) => {
      if (!chatId) return
      if (client.getQueryData<LiveAnswer>(['chat-stream', chatId])?.error === null) return
      const body = {
        text,
        model,
        document_ids: documents.map((d) => d.id),
        council_model: council,
        ...(form ? { search_form: form } : {}),
      }
      const post: Connect = (on, signal) => streamMessage(chatId, body, on, signal)
      await track(client, chatId, post, show, EMPTY(text, documents, baseline, form))
    },
    [chatId, client, show],
  )

  return { live, send, busy: live !== null && live.error === null }
}
