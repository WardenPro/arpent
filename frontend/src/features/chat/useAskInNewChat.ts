import { useRef } from 'react'
import { useNavigate } from 'react-router'
import { useCreateChat } from '../../api/chats'

/**
 * Asks a question from another page: creates its conversation and goes there,
 * where it is sent. One conversation per question: the button is only drawn
 * disabled a moment after the click, and a double click would open a second
 * conversation, left empty in the list.
 * `agentId` as `useCreateChat` takes it: left out, the general agent answers.
 */
export function useAskInNewChat() {
  const create = useCreateChat()
  const navigate = useNavigate()
  const asked = useRef(false)
  const ask = (question: string, agentId?: string | null) => {
    if (asked.current) return
    asked.current = true
    create.mutate(agentId, {
      onSuccess: (c) => void navigate(`/chat/${c.id}`, { state: { send: question } }),
      onError: () => {
        asked.current = false
      },
    })
  }
  return { ask, isPending: create.isPending, isError: create.isError }
}
