import { ArrowUp, BellRing, MessageSquare, Search } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'
import { useSearches } from '../../api/account'
import { useAgents } from '../../api/agents'
import { useChats, useCreateChat } from '../../api/chats'
import type { Me } from '../../api/client'
import { useNotifications } from '../../api/notifications'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { AgentAvatar } from '../agents/AgentAvatar'

const WHEN = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' })
const SHOWN = 4

function Card({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  const id = `home-${title.replace(/\W+/g, '-').toLowerCase()}`
  return (
    <section aria-labelledby={id} className="rounded-xl border border-line bg-panel p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h2 id={id} className="text-sm font-semibold">
          {title}
        </h2>
        {more}
      </div>
      <div className="mt-3">{children}</div>
    </section>
  )
}

// Padded beyond its text, margins giving it back: a finger-sized target, same layout.
const MORE = '-my-2 py-2 text-xs text-muted hover:text-fg'
const ROW = 'flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-panel-hover'

/** Three rows of a card's list while it loads, drawn as the list draws them. */
function RowsSkeleton({
  label,
  avatar = false,
  end = false,
}: {
  label: string
  avatar?: boolean
  end?: boolean
}) {
  return (
    <SkeletonGroup label={label} className="flex flex-col">
      {[0, 1, 2].map((i) =>
        avatar ? (
          <div key={i} className="flex items-center gap-3 px-2 py-1.5">
            <span aria-hidden className="size-9 shrink-0 rounded-full bg-panel-hover" />
            <div className="min-w-0 flex-1 space-y-2">
              <Skeleton className="h-3.5 w-2/5" />
              <Skeleton className="h-3 w-3/5" />
            </div>
          </div>
        ) : (
          <div key={i} className="flex h-8 items-center gap-2 px-2">
            <Skeleton className="size-3.5 shrink-0" />
            <Skeleton className="h-3.5 flex-1" />
            {end && <Skeleton className="h-3 w-14 shrink-0" />}
          </div>
        ),
      )}
    </SkeletonGroup>
  )
}

/** The question box: creates a conversation and sends from the chat page. */
function Ask() {
  const [text, setText] = useState('')
  const create = useCreateChat()
  const navigate = useNavigate()
  const send = () => {
    const question = text.trim()
    if (!question) return
    create.mutate(null, {
      onSuccess: (c) => void navigate(`/chat/${c.id}`, { state: { send: question } }),
    })
  }
  return (
    <form
      className="mt-6 flex items-end gap-2 rounded-xl border border-line bg-panel p-3"
      onSubmit={(e) => {
        e.preventDefault()
        send()
      }}
    >
      <textarea
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault()
            send()
          }
        }}
        rows={2}
        aria-label="Votre question"
        placeholder="Un T3 avec balcon à Nancy pour 200 000 € ? Mon budget avec 3 800 € net ?"
        className="min-h-12 flex-1 resize-none bg-transparent text-sm outline-none placeholder:text-muted"
      />
      <button
        type="submit"
        disabled={!text.trim() || create.isPending}
        aria-label="Demander à l’assistant"
        className="rounded-full bg-accent-strong p-2 text-white disabled:opacity-40"
      >
        <ArrowUp size={16} />
      </button>
    </form>
  )
}

function Conversations() {
  const query = useChats()
  const chats = (query.data ?? []).slice(0, SHOWN)
  return (
    <Card title="Reprendre une conversation">
      {query.isPending ? (
        <RowsSkeleton label="Chargement des conversations…" end />
      ) : chats.length === 0 ? (
        <p className="text-sm text-muted">Aucune conversation pour l’instant.</p>
      ) : (
        <ul>
          {chats.map((c) => (
            <li key={c.id}>
              <Link to={`/chat/${c.id}`} className={ROW}>
                <MessageSquare size={14} aria-hidden="true" className="shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{c.title}</span>
                <span className="shrink-0 text-xs text-muted">
                  {WHEN.format(new Date(c.updated_at * 1000))}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function Searches() {
  const query = useSearches()
  const searches = (query.data ?? []).slice(0, SHOWN)
  return (
    <Card
      title="Vos recherches"
      more={
        <Link to="/notifications" className={MORE}>
          Alertes
        </Link>
      }
    >
      {query.isPending ? (
        <RowsSkeleton label="Chargement des recherches…" />
      ) : searches.length === 0 ? (
        <p className="text-sm text-muted">
          Sauvegardez une recherche depuis{' '}
          <Link to="/annonces" className="text-accent-fg hover:underline">
            les annonces
          </Link>
          .
        </p>
      ) : (
        <ul>
          {searches.map((s) => (
            <li key={s.id}>
              <Link to={`/annonces${s.query ? `?${s.query}` : ''}`} className={ROW}>
                <Search size={14} aria-hidden="true" className="shrink-0 text-muted" />
                <span className="min-w-0 flex-1 truncate">{s.name}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function News() {
  const query = useNotifications()
  const items = (query.data?.items ?? []).slice(0, SHOWN)
  return (
    <Card
      title="Nouveautés"
      more={
        <Link to="/notifications" className={MORE}>
          Tout voir
        </Link>
      }
    >
      {query.isPending ? (
        <RowsSkeleton label="Chargement des nouveautés…" end />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted">Rien de neuf sur vos recherches.</p>
      ) : (
        <ul>
          {items.map((n) => (
            <li key={n.id}>
              <Link to={`/annonces/${encodeURIComponent(n.listing_id)}`} className={ROW}>
                <BellRing size={14} aria-hidden="true" className="shrink-0 text-accent-fg" />
                <span className="min-w-0 flex-1 truncate">{n.title || 'Annonce'}</span>
                <span className="shrink-0 text-xs text-muted">{n.detail.split(' · ')[0]}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function Agents() {
  const query = useAgents()
  const agents = (query.data ?? []).slice(0, SHOWN)
  return (
    <Card
      title="Agents"
      more={
        <Link to="/agents" className={MORE}>
          Tous les agents
        </Link>
      }
    >
      {query.isPending ? (
        <RowsSkeleton label="Chargement des agents…" avatar />
      ) : (
        <ul>
          {agents.map((a) => (
            <li key={a.id}>
              <Link to={`/chat?agent=${a.id}`} className={ROW}>
                <AgentAvatar agent={a} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{a.name}</span>
                  <span className="block truncate text-xs text-muted">{a.description}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

/** « Accueil » : ask straight away, or pick up where you left off. */
export function HomePage({ me }: { me: Me }) {
  const first = me.name.split(' ')[0]
  return (
    <div className="mx-auto max-w-4xl px-4 py-10 sm:px-6">
      <h1 className="text-2xl font-semibold tracking-tight">Bonjour {first}</h1>
      <p className="mt-1 text-sm text-muted">
        Posez une question à l’assistant, ou reprenez là où vous en étiez.
      </p>
      <Ask />
      {/* One explicit column on a phone: an implicit one is as wide as its
          longest unbroken line, so a long conversation title would widen the
          page sideways instead of being cut with « … ». */}
      <div className="mt-8 grid grid-cols-1 gap-4 md:grid-cols-2">
        <Conversations />
        <News />
        <Searches />
        <Agents />
      </div>
    </div>
  )
}
