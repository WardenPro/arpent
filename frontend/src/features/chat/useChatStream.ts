import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useRef, useState } from 'react'
import { streamMessage, type StreamEvent, type UiBlock } from '../../api/chats'
import type { ChatDetail, DocumentRef, SearchCriteria } from '../../api/client'

export interface LiveTool {
  id: string
  name: string
  ok?: boolean
  duration_ms?: number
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
        tools: [...live.tools, { id: e.data.id, name: e.data.name }],
      }
    case 'tool_end':
      return {
        ...live,
        tools: live.tools.map((t) =>
          t.id === e.data.id ? { ...t, ok: e.data.ok, duration_ms: e.data.duration_ms } : t,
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
  // The page's latest handler, read when a block arrives mid-stream.
  const blockHandler = useRef(onBlock)
  useEffect(() => {
    blockHandler.current = onBlock
  })
  const [live, setLive] = useState<LiveAnswer | null>(null)
  const abort = useRef<AbortController | null>(null)
  const [liveFor, setLiveFor] = useState(chatId)
  if (liveFor !== chatId) {
    setLiveFor(chatId)
    setLive(null)
  }
  useEffect(
    () => () => {
      if (!abort.current) return
      // Leaving detaches the reader. Only the Stop button stops the server.
      abort.current.abort()
      abort.current = null
      void client.invalidateQueries({ queryKey: ['chats'] })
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
      const controller = new AbortController()
      abort.current = controller
      let current = EMPTY(text, documents, baseline, form)
      // The connection dropped (a proxy, a network change): not the answer.
      let cut = false
      setLive(current)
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
            if (controller.signal.aborted) return
            current = reduce(current, e)
            setLive(current)
            if (e.event === 'ui_block') blockHandler.current?.(e.data)
          },
          controller.signal,
        )
      } catch (err) {
        if (controller.signal.aborted) return
        cut = true
        current = { ...current, error: err instanceof Error ? err.message : 'Erreur réseau' }
        setLive(current)
      }
      if (controller.signal.aborted) return
      current = { ...current, finished: true }
      setLive(current)
      // On a new conversation the page's first fetch can still be in flight,
      // started before the answer was stored; invalidating would reuse it (a
      // query with no data yet is not refetched over), and the answer would
      // vanish. Cancel it so the refetch below reads the stored turn.
      await client.cancelQueries({ queryKey: ['chat', chatId] })
      await client.invalidateQueries({ queryKey: ['chat', chatId] })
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
      if (controller.signal.aborted) return
      abort.current = null
      const stored = client.getQueryData<ChatDetail>(['chat', chatId])
      const goesOn = cut && (!!stored?.pending || (stored?.messages.length ?? 0) > baseline + 1)
      setLive(current.error && !goesOn ? current : null)
    },
    [chatId, client],
  )

  return { live, send, busy: live !== null && live.error === null }
}
