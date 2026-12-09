import { ArrowLeft, PanelLeft, Search, SquarePen } from 'lucide-react'
import { useState } from 'react'
import { Link, NavLink } from 'react-router'
import { useClearRecent, useFavorites, useMonth, useRecent, useSearches } from '../api/account'
import { useAgents } from '../api/agents'
import { useChats } from '../api/chats'
import { useNotifications } from '../api/notifications'
import type { Me } from '../api/client'
import { AgentAvatar } from '../features/agents/AgentAvatar'
import { EXPLORER, NOTIFICATIONS, PRICING } from '../lib/nav'
import { AccountMenu } from './AccountMenu'
import { NavEntry } from './NavEntry'
import { SavedList } from './SavedList'
import { Skeleton, SkeletonGroup } from './Skeleton'
import { EmptyHint, SidebarSection } from './SidebarSection'
import { ThemeToggle } from './ThemeToggle'

interface Props {
  me: Me
  collapsed: boolean
  onToggle: () => void
}

/**
 * The left rail of the reference captures. Favourites, saved searches and
 * recent views are the signed-in user's own (Lot 3), chats too (Lot 5),
 * and the agents list starts a chat with one (Lot 7).
 */
export function Sidebar({ me, collapsed, onToggle }: Props) {
  const unread = useNotifications().data?.unread ?? 0
  const monthQuery = useMonth()
  if (collapsed) {
    // A phone keeps only the button, floating over the page's top-left corner:
    // a full-height rail would be an empty strip eating a tenth of the width.
    return (
      <aside className="fixed top-2 left-2 z-30 md:static md:flex md:w-12 md:shrink-0 md:flex-col md:items-center md:border-r md:border-line md:bg-panel md:py-3">
        <button
          type="button"
          onClick={onToggle}
          aria-label="Déplier la barre latérale"
          className="rounded-md border border-line bg-panel p-1.5 text-muted shadow-sm hover:bg-panel-hover hover:text-fg md:border-transparent md:bg-transparent md:shadow-none"
        >
          <PanelLeft size={16} />
        </button>
      </aside>
    )
  }
  return (
    <>
      {/* On a phone the open rail is a drawer over the page; a tap beside it folds it. */}
      <button
        type="button"
        tabIndex={-1}
        onClick={onToggle}
        aria-label="Fermer le menu"
        className="fixed inset-0 z-30 bg-black/50 md:hidden"
      />
      <aside
        aria-label="Navigation principale"
        className="fixed inset-y-0 left-0 z-40 flex w-72 max-w-[85vw] flex-col overflow-y-auto border-r border-line bg-panel px-2 py-3 shadow-xl md:static md:z-auto md:w-60 md:max-w-none md:shrink-0 md:shadow-none"
      >
        <div className="flex items-center justify-between px-2">
          <span className="text-sm font-semibold tracking-tight">lbc</span>
          <div className="flex items-center gap-0.5">
            <Link
              to="/annonces"
              aria-label="Rechercher"
              className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
            >
              <Search size={16} />
            </Link>
            <ThemeToggle />
            <button
              type="button"
              onClick={onToggle}
              aria-label="Replier la barre latérale"
              className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
            >
              <ArrowLeft size={16} />
            </button>
          </div>
        </div>

        <section className="mt-5">
          <p className="px-2 text-xs text-muted">Explorer</p>
          <nav className="mt-1.5 flex flex-col gap-0.5">
            {EXPLORER.map((item) => (
              <NavEntry key={item.to} item={item} />
            ))}
          </nav>
        </section>

        <RecentChats />
        <PersonalBlocks />

        <section className="mt-5">
          <p className="px-2 text-xs text-muted">Vos alertes</p>
          <div className="mt-1.5">
            <NavEntry item={NOTIFICATIONS} badge={unread} />
          </div>
        </section>
        <YourAgents />

        <div className="mt-auto pt-5">
          <NavEntry item={PRICING} />
          {monthQuery.isPending ? (
            <MonthGaugeSkeleton />
          ) : (
            <MonthGauge value={monthQuery.data?.percent ?? 0} />
          )}
          <AccountMenu me={me} />
        </div>
      </aside>
    </>
  )
}

const CHATS_SHOWN = 5
const AGENTS_SHOWN = 3

/** « Vos agents » : yours first, then the provided ones; each starts a chat. */
function YourAgents() {
  const agentsQuery = useAgents()
  const all = agentsQuery.data ?? []
  const agents = [...all.filter((a) => !a.system), ...all.filter((a) => a.system)]
  return (
    <SidebarSection title="Vos agents" loading={agentsQuery.isPending} rows="avatar">
      {agents.length === 0 ? (
        <EmptyHint>Aucun agent.</EmptyHint>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {agents.slice(0, AGENTS_SHOWN).map((a) => (
            <li key={a.id}>
              <Link
                to={`/chat?agent=${a.id}`}
                className="flex items-center gap-2 truncate rounded-md px-2 py-1 text-sm hover:bg-panel-hover"
              >
                <AgentAvatar agent={a} size="sm" />
                <span className="truncate">{a.name}</span>
              </Link>
            </li>
          ))}
          {agents.length > AGENTS_SHOWN && (
            <li>
              <Link to="/agents" className="px-2 py-1 text-xs text-muted hover:text-fg">
                Voir les {agents.length - AGENTS_SHOWN} autres
              </Link>
            </li>
          )}
        </ul>
      )}
    </SidebarSection>
  )
}

function RecentChats() {
  const chatsQuery = useChats()
  const chats = chatsQuery.data ?? []
  const [all, setAll] = useState(false)
  const shown = all ? chats : chats.slice(0, CHATS_SHOWN)
  return (
    <SidebarSection
      title="Chats récents"
      loading={chatsQuery.isPending}
      action={
        <Link to="/chat" aria-label="Nouveau chat" className="hover:text-fg">
          <SquarePen size={13} />
        </Link>
      }
    >
      {chats.length === 0 ? (
        <EmptyHint>Vos conversations apparaîtront ici.</EmptyHint>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {shown.map((c) => (
            <li key={c.id}>
              <NavLink
                to={`/chat/${c.id}`}
                className={({ isActive }) =>
                  `block truncate rounded-md px-2 py-1 text-sm hover:bg-panel-hover ${isActive ? 'bg-panel-hover' : ''}`
                }
              >
                {c.pending && (
                  <span
                    role="img"
                    aria-label="Réponse en cours"
                    title="Réponse en cours"
                    className="mr-1.5 inline-block size-2 animate-pulse rounded-full bg-accent align-middle"
                  />
                )}
                {c.title}
              </NavLink>
            </li>
          ))}
          {chats.length > CHATS_SHOWN && (
            <li>
              <button
                type="button"
                onClick={() => setAll(!all)}
                className="px-2 py-1 text-xs text-muted hover:text-fg"
              >
                {all ? 'Voir moins' : `Voir les ${chats.length - CHATS_SHOWN} autres`}
              </button>
            </li>
          )}
        </ul>
      )}
    </SidebarSection>
  )
}

function PersonalBlocks() {
  const favoritesQuery = useFavorites()
  const favorites = favoritesQuery.data ?? []
  const recentQuery = useRecent()
  const recent = recentQuery.data ?? []
  const searchesQuery = useSearches()
  const searches = searchesQuery.data ?? []
  const clear = useClearRecent()
  return (
    <>
      <SidebarSection title="Favoris" loading={favoritesQuery.isPending} rows="thumb">
        <SavedList items={favorites} empty="Aucun favori." />
      </SidebarSection>
      <SidebarSection title="Recherches" loading={searchesQuery.isPending}>
        {searches.length === 0 ? (
          <EmptyHint>Aucune recherche sauvegardée.</EmptyHint>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {searches.slice(0, 5).map((s) => (
              <li key={s.id}>
                <Link
                  to={`/annonces${s.query ? `?${s.query}` : ''}`}
                  className="block truncate rounded-md px-2 py-1 text-sm hover:bg-panel-hover"
                >
                  {s.name}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </SidebarSection>
      <SidebarSection
        title="Vues récemment"
        loading={recentQuery.isPending}
        rows="thumb"
        action={
          recent.length > 0 ? (
            <button type="button" onClick={() => clear.mutate()} className="text-xs hover:text-fg">
              Effacer
            </button>
          ) : null
        }
      >
        <SavedList items={recent} empty="Aucune annonce consultée." />
      </SidebarSection>
    </>
  )
}

/** The month gauge while its figure is on its way: a label row, then the bar. */
function MonthGaugeSkeleton() {
  return (
    <SkeletonGroup label="Chargement de votre mois…" className="mt-3 px-2">
      <div className="flex h-4 items-center justify-between">
        <Skeleton className="h-2.5 w-20" />
        <Skeleton className="h-2.5 w-8" />
      </div>
      <Skeleton className="mt-1.5 h-1 w-full" />
    </SkeletonGroup>
  )
}

function MonthGauge({ value }: { value: number }) {
  const pct = Math.max(0, Math.min(100, Math.round(value)))
  return (
    <div className="mt-3 px-2">
      <div className="flex justify-between text-xs">
        <span className="text-muted">Votre mois</span>
        <span>{pct} %</span>
      </div>
      <div
        role="progressbar"
        aria-label="Quota mensuel utilisé"
        aria-valuenow={pct}
        aria-valuemin={0}
        aria-valuemax={100}
        className="mt-1.5 h-1 rounded-full bg-line"
      >
        <div className="h-1 rounded-full bg-accent" style={{ width: `${pct}%` }} />
      </div>
    </div>
  )
}
