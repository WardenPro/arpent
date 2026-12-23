import { Trash2 } from 'lucide-react'
import { useLocation, useNavigate } from 'react-router'
import { useDeleteChat } from '../api/chats'

/** The bin of a conversation's row. Deleting the one on screen opens a new one. */
export function DeleteChat({
  chat,
  // Stryker disable next-line StringLiteral: another word in place of '' adds a class no rule styles
  className = '',
}: {
  chat: { id: string; title: string }
  className?: string
}) {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const remove = useDeleteChat((id) => {
    if (pathname === `/chat/${id}`) void navigate('/chat', { replace: true })
  })
  const ask = `Supprimer « ${chat.title} » ? La conversation sera effacée définitivement.`
  return (
    <button
      type="button"
      onClick={() => {
        if (window.confirm(ask)) remove.mutate(chat.id)
      }}
      disabled={remove.isPending}
      aria-label={`Supprimer ${chat.title}`}
      title="Supprimer"
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      className={`shrink-0 rounded-md p-2 text-muted hover:text-fg disabled:opacity-40 ${className}`}
    >
      <Trash2 size={14} aria-hidden="true" />
    </button>
  )
}
