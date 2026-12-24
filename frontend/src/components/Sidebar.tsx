import {
  ArrowLeft,
  Bookmark,
  Heart,
  PanelLeft,
  Search,
  SquarePen,
  type LucideIcon,
} from 'lucide-react'
import { useState } from 'react'
import { Link, NavLink } from 'react-router'
import { useClearRecent, useFavorites, useMonth, useRecent, useSearches } from '../api/account'
import { useChats } from '../api/chats'
import { useNotifications } from '../api/notifications'
import type { Me, Month } from '../api/client'
import { EXPLORER, FAVORITES_PAGE, listingsUrl, NOTIFICATIONS, PRICING } from '../lib/nav'
import { AccountMenu } from './AccountMenu'
import { DeleteChat } from './DeleteChat'
import { NavEntry } from './NavEntry'
import { SavedList } from './SavedList'
import { Skeleton, SkeletonGroup } from './Skeleton'
import { EmptyHint, SidebarSection } from './SidebarSection'
import { useSwipeToClose } from './useSwipeToClose'
import { useUnroll } from './useUnroll'
import { ThemeToggle } from './ThemeToggle'

interface Props {
  me: Me
  collapsed: boolean
  onToggle: () => void
}

/**
 * The left rail of the reference captures. Favourites, saved searches and
 * recent views are the signed-in user's own (Lot 3), chats too (Lot 5).
 *
 * Three bands: the header, the lists and, under a rule, « Tarifs », the month
 * gauge and the account. On a wide screen the lists are the only part that
 * scrolls and the last band stays pinned to the bottom edge. On a phone that
 * band would take half of a small screen and leave the lists a sliver to
 * scroll in, so there the whole drawer scrolls as one page instead.
 */
export function Sidebar({ me, collapsed, onToggle }: Props) {
  const unread = useNotifications().data?.unread ?? 0
  const monthQuery = useMonth()
  const swipe = useSwipeToClose(onToggle)
  if (collapsed) return <FoldedRail me={me} unread={unread} onToggle={onToggle} />
  return (
    <>
      {/* On a phone the open rail is a drawer over the page; a tap beside it,
          or a swipe to the left on it, folds it. */}
      <button
        type="button"
        tabIndex={-1}
        onClick={onToggle}
        aria-label="Fermer le menu"
        className="fixed inset-0 z-30 animate-fade-in bg-black/50 motion-reduce:animate-none md:hidden"
      />
      <aside
        aria-label="Navigation principale"
        {...swipe.handlers}
        style={
          swipe.offset
            ? { transform: `translateX(${swipe.offset}px)`, transition: 'none' }
            : undefined
        }
        className="fixed inset-y-0 left-0 z-40 flex w-72 max-w-[85vw] touch-pan-y animate-drawer-in flex-col overflow-y-auto overscroll-contain border-r border-line bg-panel pt-[calc(0.75rem+env(safe-area-inset-top))] pb-[calc(0.75rem+env(safe-area-inset-bottom))] shadow-xl transition-transform motion-reduce:animate-none md:static md:z-auto md:w-60 md:max-w-none md:shrink-0 md:animate-none md:overflow-hidden md:py-3 md:shadow-none"
      >
        <div className="flex shrink-0 items-center justify-between px-4">
          <span className="flex items-center gap-2 text-sm font-semibold tracking-tight">
            <img src="/favicon.svg" alt="" width={18} height={18} />
            Arpent
          </span>
          <div className="flex items-center gap-0.5">
            <Link
              to="/annonces"
              aria-label="Rechercher"
              className="rounded-md p-2 text-muted hover:bg-panel-hover hover:text-fg md:p-1.5"
            >
              <Search size={16} />
            </Link>
            <ThemeToggle />
            <button
              type="button"
              onClick={onToggle}
              aria-label="Replier la barre latérale"
              className="rounded-md p-2 text-muted hover:bg-panel-hover hover:text-fg md:p-1.5"
            >
              <ArrowLeft size={16} />
            </button>
          </div>
        </div>

        <div className="sidebar-lists flex-1 px-2 pb-3 md:min-h-0 md:overflow-y-auto">
          <section className="mt-4 md:mt-5">
            <p className="px-2 text-xs text-muted">Explorer</p>
            <nav className="mt-1.5 flex flex-col gap-0.5">
              {EXPLORER.map((item) => (
                <NavEntry key={item.to} item={item} />
              ))}
            </nav>
          </section>

          <RecentChats />
          <PersonalBlocks />

          <section className="mt-4 md:mt-5">
            <p className="px-2 text-xs text-muted">Vos alertes</p>
            <div className="mt-1.5">
              <NavEntry item={NOTIFICATIONS} badge={unread} />
            </div>
          </section>
        </div>

        <div className="shrink-0 border-t border-line px-2 pt-3">
          <NavEntry item={PRICING} />
          {monthQuery.isPending ? (
            <MonthGaugeSkeleton />
          ) : (
            monthQuery.data && <MonthGauge month={monthQuery.data} />
          )}
          <AccountMenu me={me} />
        </div>
      </aside>
    </>
  )
}

/**
 * The folded rail: the same destinations, as icons (capture of the split
 * view). The saved searches have no page of their own: their icon unfolds the
 * rail. A phone keeps only the button, floating over the
 * page's top-left corner: a full-height strip would eat a tenth of the width.
 */
function FoldedRail({ me, unread, onToggle }: { me: Me; unread: number; onToggle: () => void }) {
  return (
    <aside
      aria-label="Raccourcis"
      className="fixed top-2 left-2 z-30 md:static md:flex md:w-full md:shrink-0 md:flex-col md:items-center md:overflow-y-auto md:border-r md:border-line md:bg-panel md:py-5"
    >
      <Link to="/" aria-label="Arpent" className="mb-3 hidden md:block">
        <img src="/favicon.svg" width={26} height={26} alt="" />
      </Link>
      <button
        type="button"
        onClick={onToggle}
        aria-label="Déplier la barre latérale"
        title="Déplier la barre latérale"
        className="rounded-md border border-line bg-panel p-1.5 text-muted shadow-sm hover:bg-panel-hover hover:text-fg md:border-transparent md:bg-transparent md:p-2 md:shadow-none"
      >
        <PanelLeft size={18} />
      </button>
      <nav
        aria-label="Navigation"
        className="mt-4 hidden shrink-0 flex-col items-center gap-1.5 md:flex"
      >
        {EXPLORER.slice(0, 1).map((item) => (
          <RailLink key={item.to} to={item.to} label={item.label} icon={item.icon} />
        ))}
        <RailLink to="/chat" label="Nouveau chat" icon={SquarePen} />
        {EXPLORER.slice(1).map((item) => (
          <RailLink key={item.to} to={item.to} label={item.label} icon={item.icon} />
        ))}
        <RailLink to={FAVORITES_PAGE} label="Favoris" icon={Heart} />
        <RailButton label="Recherches sauvegardées" icon={Bookmark} onClick={onToggle} />
        <span aria-hidden className="my-2 h-px w-6 bg-line" />
        <RailLink
          to={NOTIFICATIONS.to}
          label={unread ? `Notifications, ${unread} non lues` : NOTIFICATIONS.label}
          icon={NOTIFICATIONS.icon}
          dot={unread > 0}
        />
      </nav>
      <div className="mt-auto hidden shrink-0 flex-col items-center gap-2 md:flex">
        <RailLink to={PRICING.to} label={PRICING.label} icon={PRICING.icon} />
        <Link
          to="/compte"
          aria-label={`Mon compte (${me.name})`}
          title={me.name}
          className="flex h-8 w-8 items-center justify-center rounded-full bg-accent-strong text-xs font-semibold text-white hover:opacity-90"
        >
          {me.name.slice(0, 1).toUpperCase()}
        </Link>
      </div>
    </aside>
  )
}

const RAIL_ITEM =
  'relative flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-panel-hover hover:text-fg'

function RailLink({
  to,
  label,
  icon: Icon,
  dot = false,
}: {
  to: string
  label: string
  icon: LucideIcon
  dot?: boolean
}) {
  return (
    <NavLink
      to={to}
      end={to === '/' || to === '/chat'}
      aria-label={label}
      title={label}
      className={({ isActive }) =>
        isActive ? `${RAIL_ITEM} bg-accent/10 text-accent-fg` : RAIL_ITEM
      }
    >
      <Icon size={18} />
      {dot && (
        <span aria-hidden className="absolute top-1.5 right-1.5 size-2 rounded-full bg-accent" />
      )}
    </NavLink>
  )
}

function RailButton({
  label,
  icon: Icon,
  onClick,
}: {
  label: string
  icon: LucideIcon
  onClick: () => void
}) {
  return (
    <button type="button" onClick={onClick} aria-label={label} title={label} className={RAIL_ITEM}>
      <Icon size={18} />
    </button>
  )
}

const CHATS_SHOWN = 5
const CHAT_ROW =
  // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
  'block truncate rounded-md px-2 py-1.5 text-sm group-focus-within:pr-8 group-hover:bg-panel-hover group-hover:pr-8 md:py-1 pointer-coarse:pr-8'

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
        <Link to="/chat" aria-label="Nouveau chat" className="-m-2 p-2 hover:text-fg">
          <SquarePen size={13} />
        </Link>
      }
    >
      {chats.length === 0 ? (
        <EmptyHint>Vos conversations apparaîtront ici.</EmptyHint>
      ) : (
        <ul className="flex flex-col gap-0.5">
          {shown.map((c) => (
            <li key={c.id} className="group relative">
              <NavLink
                to={`/chat/${c.id}`}
                className={({ isActive }) => (isActive ? `${CHAT_ROW} bg-panel-hover` : CHAT_ROW)}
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
              {/* With a mouse, only on the row pointed at; a finger has no hover. */}
              <DeleteChat
                chat={c}
                className="absolute inset-y-0 right-0 py-0 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 pointer-coarse:opacity-100"
              />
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
  const { shown: shownSearches, toggle: searchesToggle } = useUnroll(searches)
  const clear = useClearRecent()
  return (
    <>
      <SidebarSection
        title="Favoris"
        loading={favoritesQuery.isPending}
        rows="thumb"
        action={
          <Link
            to={FAVORITES_PAGE}
            aria-label="Tout voir : favoris"
            className="-my-1.5 py-1.5 hover:text-fg"
          >
            Tout voir
          </Link>
        }
      >
        <SavedList items={favorites} empty="Aucun favori." />
      </SidebarSection>
      <SidebarSection title="Recherches" loading={searchesQuery.isPending}>
        {searches.length === 0 ? (
          <EmptyHint>Aucune recherche sauvegardée.</EmptyHint>
        ) : (
          <ul className="flex flex-col gap-0.5">
            {shownSearches.map((s) => (
              <li key={s.id}>
                <Link
                  to={listingsUrl(s.query)}
                  className="block truncate rounded-md px-2 py-1.5 text-sm hover:bg-panel-hover md:py-1"
                >
                  {s.name}
                </Link>
              </li>
            ))}
            {searchesToggle}
          </ul>
        )}
      </SidebarSection>
      <SidebarSection
        title="Vues récemment"
        loading={recentQuery.isPending}
        rows="thumb"
        action={
          recent.length > 0 ? (
            <button
              type="button"
              onClick={() => clear.mutate()}
              className="-my-1.5 py-1.5 text-xs hover:text-fg"
            >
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

/** The questions asked, or the month's cost for who has none counted, or whose cost runs ahead. */
function MonthGauge({ month }: { month: Month }) {
  const { questions, limit_questions: given, once } = month
  const pct = Math.min(100, Math.round(month.percent))
  const counted = given > 0 && (100 * questions) / given >= Math.floor(month.percent)
  const label = !counted ? 'Votre mois' : once ? 'Questions offertes' : 'Questions du mois'
  return (
    <div className="mt-3 px-2">
      <div className="flex justify-between text-xs">
        <span className="text-muted">{label}</span>
        <span>{counted ? `${Math.min(questions, given)} sur ${given}` : `${pct} %`}</span>
      </div>
      <div
        role="progressbar"
        aria-label={once ? 'Questions offertes utilisées' : 'Quota mensuel utilisé'}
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
