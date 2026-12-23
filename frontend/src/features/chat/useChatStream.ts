import { skipToken, useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef } from 'react'
import { accountChanged } from '../../api/account'
import { streamMessage, type StreamEvent, type UiBlock } from '../../api/chats'
import type { ChatDetail, DocumentRef, SearchCriteria } from '../../api/client'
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

/**
 * Sends a message and follows its stream. When the stream ends — answered,
 * failed or cut — the conversation is refetched: the server stored every step
 * as it went, so the refetch is the truth and the live copy is dropped.
 */
export function useChatStream(chatId: string | undefined, onBlock?: (block: UiBlock) => void) {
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
      const key = ['chat-stream', chatId]
      if (client.getQueryData<LiveAnswer>(key)?.error === null) return
      const controller = new AbortController()
      let current = EMPTY(text, documents, baseline, form)
      // A late event must never restore data cleared on logout, or replace a new turn.
      const active = () => client.getQueryData(key) === current
      const publish = (next: LiveAnswer) => {
        current = next
        client.setQueryData(key, current)
      }
      // The connection dropped (a proxy, a network change): not the answer.
      let cut = false
      publish(current)
      try {
        await streamMessage(
          chatId,
          {
            text,
            model,
            document_ids: documents.map((d) => d.id),
            council_model: council,
            ...(form ? { search_form: form } : {}),
          },
          (e) => {
            if (!active()) return controller.abort()
            publish(reduce(current, e))
            // Wherever the person is by now, the page shows the new favourite or alert.
            if (e.event === 'ui_block' && e.data.type === 'action') accountChanged(client)
            if (e.event === 'ui_block' && page.current?.chatId === chatId) {
              page.current.onBlock?.(e.data)
            }
          },
          controller.signal,
        )
      } catch (err) {
        if (!active()) return
        cut = true
        publish({ ...current, error: err instanceof Error ? err.message : 'Erreur réseau' })
      }
      if (!active()) return
      publish({ ...current, finished: true })
      // On a new conversation the page's first fetch can still be in flight,
      // started before the answer was stored; invalidating would reuse it (a
      // query with no data yet is not refetched over), and the answer would
      // vanish. Cancel it so the refetch below reads the stored turn.
      await client.cancelQueries({ queryKey: ['chat', chatId] })
      await client.invalidateQueries({
        queryKey: ['chat', chatId],
        refetchType: cut ? 'all' : 'active',
      })
      void client.invalidateQueries({ queryKey: ['chats'] })
      void client.invalidateQueries({ queryKey: ['me', 'month'] })
      // The assistant may have written your profile or kept a document, when
      // asked (`update_profile`, `keep_document`): no fetch unless they are shown.
      void client.invalidateQueries({ queryKey: ['me', 'profile'] })
      void client.invalidateQueries({ queryKey: ['documents'] })
      // The answer goes on on the server when only the connection dropped
      // (`turns.py`): the stored copy, polled while it is pending, takes over
      // rather than a frozen live copy drawn above it. Keep a failure visible
      // otherwise: there may be no stored answer to show instead.
      if (!active()) return
      const stored = client.getQueryData<ChatDetail>(['chat', chatId])
      const goesOn = cut && (!!stored?.pending || (stored?.messages.length ?? 0) > baseline + 1)
      if (!current.error || goesOn) client.setQueryData(key, null)
    },
    [chatId, client],
  )

  return { live, send, busy: live !== null && live.error === null }
}
