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
  const month = useMonth().data
  if (collapsed) {
    return (
      <aside className="flex w-12 flex-col items-center border-r border-line bg-panel py-3">
        <button
          type="button"
          onClick={onToggle}
          aria-label="Déplier la barre latérale"
          className="rounded-md p-1.5 text-muted hover:bg-panel-hover hover:text-fg"
        >
          <PanelLeft size={16} />
        </button>
      </aside>
    )
  }
  return (
    <aside
      aria-label="Navigation principale"
      className="flex w-60 shrink-0 flex-col overflow-y-auto border-r border-line bg-panel px-2 py-3"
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
        <MonthGauge value={month?.percent ?? 0} />
        <AccountMenu me={me} />
      </div>
    </aside>
  )
}

const CHATS_SHOWN = 5
const AGENTS_SHOWN = 3

/** « Vos agents » : yours first, then the provided ones; each starts a chat. */
function YourAgents() {
  const all = useAgents().data ?? []
  const agents = [...all.filter((a) => !a.system), ...all.filter((a) => a.system)]
  return (
    <SidebarSection title="Vos agents">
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
  const chats = useChats().data ?? []
  const [all, setAll] = useState(false)
  const shown = all ? chats : chats.slice(0, CHATS_SHOWN)
  return (
    <SidebarSection
      title="Chats récents"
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
  const favorites = useFavorites().data ?? []
  const recent = useRecent().data ?? []
  const searches = useSearches().data ?? []
  const clear = useClearRecent()
  return (
    <>
      <SidebarSection title="Favoris">
        <SavedList items={favorites} empty="Aucun favori." />
      </SidebarSection>
      <SidebarSection title="Recherches">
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
