import {
  ArrowUpRight,
  Calculator,
  FileText,
  Sparkles,
  Bell,
  ArrowUp,
  BellRing,
  MessageSquare,
  Search,
} from 'lucide-react'
import { useRef, useState, type ReactNode } from 'react'
import { Link, useNavigate } from 'react-router'
import { SavedList } from '../../components/SavedList'
import { useFavorites, useSearches } from '../../api/account'
import { useAgents } from '../../api/agents'
import { useChats, useCreateChat } from '../../api/chats'
import type { Me } from '../../api/client'
import { useNotifications } from '../../api/notifications'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { listingsUrl } from '../../lib/nav'
import { AgentAvatar } from '../agents/AgentAvatar'

const WHEN = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium' })
const SHOWN = 4

function Card({ title, more, children }: { title: string; more?: ReactNode; children: ReactNode }) {
  const id = `home-${title.replace(/\W+/g, '-').toLowerCase()}`
  return (
    <section
      aria-labelledby={id}
      className="min-w-0 rounded-2xl border border-line bg-panel p-5 @lg:p-6"
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 id={id} className="font-semibold tracking-tight">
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
// Stryker disable next-line StringLiteral: layout classes only, the rows' links and names stay the same
const ROW = 'flex items-center gap-3 rounded-lg px-1 py-3 text-sm hover:bg-panel-hover'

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

function Conversations() {
  const query = useChats()
  const chats = (query.data ?? []).slice(0, SHOWN)
  return (
    <Card
      title="Conversations"
      more={
        <Link to="/chat" className={MORE}>
          Nouveau chat
        </Link>
      }
    >
      {query.isPending ? (
        <RowsSkeleton label="Chargement des conversations…" end />
      ) : chats.length === 0 ? (
        <p className="text-sm text-muted">Aucune conversation pour l’instant.</p>
      ) : (
        <ul className="divide-y divide-line">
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
        <ul className="divide-y divide-line">
          {searches.map((s) => (
            <li key={s.id}>
              <Link to={listingsUrl(s.query)} className={ROW}>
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
  const latest = query.data?.items[0]
  const unread = query.data?.unread ?? 0
  return (
    <section
      aria-labelledby="news"
      className="relative flex min-h-64 min-w-0 flex-col justify-end overflow-hidden rounded-2xl border border-line bg-neutral-900 p-5 text-white @lg:p-7"
    >
      <img src="/mosaique.svg" alt="" className="absolute inset-0 size-full object-cover" />
      <div className="relative isolate pt-24">
        {/* The veil is as tall as the text it backs, so the town above stays in full light. */}
        <div className="absolute -inset-x-7 top-6 -bottom-7 -z-10 bg-linear-to-t from-black/95 via-black/75 via-65% to-transparent" />
        <Link to="/notifications" className="flex items-center justify-between gap-2">
          <h2
            id="news"
            className="text-xs font-semibold tracking-[.14em] text-orange-300 uppercase"
          >
            Nouveautés
            {unread > 0 && (
              <span aria-hidden="true">
                {' '}
                · {unread} non {unread === 1 ? 'lue' : 'lues'}
              </span>
            )}
          </h2>
          <span className="rounded-xl bg-accent p-2.5 text-black">
            <ArrowUpRight size={20} />
            <span className="sr-only">Tout voir</span>
          </span>
        </Link>
        {query.isPending ? (
          <RowsSkeleton label="Chargement des nouveautés…" end />
        ) : query.isError ? (
          <p>Alertes indisponibles.</p>
        ) : !latest ? (
          <p className="mt-2 text-xl font-semibold">Rien de neuf sur vos recherches.</p>
        ) : (
          <Link
            to={`/annonces/${encodeURIComponent(latest.listing_id)}`}
            className="mt-1 block hover:underline"
          >
            <span className="block truncate text-2xl font-semibold tracking-tight">
              {latest.title || 'Annonce'}
            </span>
            <span className="mt-2 flex items-center gap-2 text-sm">
              <BellRing size={16} className="shrink-0 text-orange-300" />
              <span className="truncate">{latest.detail.split(' · ')[0]}</span>
            </span>
          </Link>
        )}
      </div>
    </section>
  )
}

function Favorites() {
  const query = useFavorites()
  return (
    <Card title="Favoris">
      {query.isPending ? (
        <RowsSkeleton label="Chargement des favoris…" avatar />
      ) : (
        <SavedList items={query.data ?? []} empty="Aucun favori." />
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
        <ul className="divide-y divide-line">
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
      <h1 className="mb-7 text-3xl font-semibold tracking-tight wrap-anywhere @2xl:text-[2.75rem]">
        Bonjour {first}
        <span aria-hidden="true" className="text-accent">
          .
        </span>
      </h1>
      <div className="grid grid-cols-1 gap-5 @4xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
        <Ask />
        <News />
      </div>
      <div className="mt-5 grid grid-cols-1 items-stretch gap-5 @2xl:grid-cols-2 @5xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)_minmax(0,1fr)]">
        <Conversations />
        <Agents />
        <div className="grid min-w-0 grid-cols-1 gap-5 @2xl:col-span-2 @2xl:grid-cols-2 @5xl:col-span-1 @5xl:grid-cols-1">
          <Searches />
          <Favorites />
        </div>
      </div>
    </div>
  )
}
