import { ArrowUp, Bell, Calculator, FileText, Search, Sparkles } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router'
import { useAgents } from '../../api/agents'
import { useCreateChat } from '../../api/chats'
import type { Me } from '../../api/client'
import { useNotifications } from '../../api/notifications'
import { Conversations } from './Conversations'
import { Favorites } from './Favorites'
import { News } from './News'
import { Searches } from './Searches'

/** The question box: creates a conversation and sends from the chat page. */
function Ask() {
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const [agentId, setAgentId] = useState('')
  const agents = useAgents().data ?? []
  const create = useCreateChat()
  const navigate = useNavigate()
  const send = () => {
    const question = text.trim()
    if (!question || create.isPending) return
    create.mutate(agentId || null, {
      onSuccess: (c) => void navigate(`/chat/${c.id}`, { state: { send: question } }),
    })
  }
  return (
    <section className="min-w-0 rounded-2xl border border-line bg-panel bg-[radial-gradient(ellipse_at_top_right,rgba(240,97,45,.21),transparent_65%)] p-5 @lg:p-7">
      <p className="text-xs font-semibold tracking-[.14em] text-accent-fg uppercase">
        Assistant Arpent
      </p>
      <h2 className="my-5 text-xl font-semibold tracking-tight @lg:text-2xl">
        Que cherchez-vous aujourd’hui ?
      </h2>
      <form
        className="rounded-2xl border border-fg/20 bg-panel p-4 shadow-sm focus-within:border-accent"
        onSubmit={(e) => {
          e.preventDefault()
          send()
        }}
      >
        <textarea
          ref={input}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault()
              send()
            }
          }}
          rows={2}
          aria-label="Votre question"
          placeholder="Posez une question sur votre projet immobilier…"
          className="block w-full resize-none bg-transparent outline-none placeholder:text-muted"
        />
        <div className="mt-4 flex items-center justify-between gap-2">
          <label className="flex min-w-0 items-center gap-2 rounded-full border border-line bg-panel-hover px-3 py-2 text-xs">
            <Sparkles size={16} className="shrink-0 text-accent-fg" />
            <select
              className="min-w-0 max-w-48 truncate bg-panel-hover"
              aria-label="Choisir un agent"
              value={agentId}
              onChange={(e) => setAgentId(e.target.value)}
            >
              <option value="">Agent par défaut</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="submit"
            disabled={!text.trim() || create.isPending}
            aria-label="Demander à l’assistant"
            className="rounded-xl bg-accent p-2.5 text-black disabled:cursor-not-allowed disabled:opacity-70"
          >
            <ArrowUp size={20} />
          </button>
        </div>
        {create.isError && (
          <p role="alert" className="mt-2 text-sm">
            Envoi impossible. Réessayez.
          </p>
        )}
      </form>
      <div className="mt-5 flex flex-wrap gap-2 text-xs [&>*]:flex [&>*]:items-center [&>*]:gap-2 [&>*]:rounded-full [&>*]:border [&>*]:border-line [&>*]:px-3 [&>*]:py-2 [&>*:hover]:bg-panel-hover">
        <Link to="/annonces">
          <Search size={15} />
          Trouver un bien
        </Link>
        <button
          type="button"
          onClick={() => {
            if (!text.trim())
              setText('Quel est mon budget pour acheter avec un revenu mensuel net de ')
            // Stryker disable next-line OptionalChaining: the ref is set while its button is on screen
            input.current?.focus()
          }}
        >
          <Calculator size={15} />
          Estimer mon budget
        </button>
        <Link to="/documents">
          <FileText size={15} />
          Mes documents
        </Link>
      </div>
    </section>
  )
}

/** « Accueil » : ask, pick up a conversation, then see the ads of your searches and favourites. */
export function HomePage({ me }: { me: Me }) {
  const first = me.name.trim().split(' ')[0] || me.email
  const unread = useNotifications().data?.unread ?? 0
  return (
    <div className="@container mx-auto max-w-[1440px] px-4 pt-3 pb-10 md:px-8 md:pt-8 xl:px-12">
      <div className="mb-6 flex items-center gap-5 pl-10 text-sm font-medium md:pl-0">
        Accueil
        <Link
          to="/annonces"
          aria-label="Rechercher un bien"
          className="ml-auto p-1 text-muted hover:text-fg"
        >
          <Search size={19} />
        </Link>
        <Link
          to="/notifications"
          aria-label={`Mes alertes (${unread} non lues)`}
          className="relative p-1 text-muted hover:text-fg"
        >
          <Bell size={19} />
          {unread > 0 && <span className="absolute top-0 right-0 size-2 rounded-full bg-accent" />}
        </Link>
        <Link
          to="/compte"
          aria-label="Voir mon compte"
          className="grid size-9 place-items-center rounded-full bg-accent-strong font-semibold text-white"
        >
          {first.slice(0, 1).toUpperCase()}
        </Link>
      </div>
      <div className="mb-7 flex flex-wrap items-center justify-between gap-x-6 gap-y-4">
        <h1 className="text-3xl font-semibold tracking-tight wrap-anywhere @2xl:text-[2.75rem]">
          Bonjour {first}
          <span aria-hidden="true" className="text-accent">
            .
          </span>
        </h1>
        <News />
      </div>
      <div className="grid grid-cols-1 gap-5 @4xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
        <Ask />
        <Conversations />
      </div>
      <Searches />
      <Favorites />
    </div>
  )
}
