import { Archive, BellRing, CheckCheck, Sparkles, TrendingDown } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router'
import {
  useAlertSettings,
  useSearches,
  useSetAlerts,
  useSetFavoritesEmail,
  WATCH_EVERY,
  type AlertSwitches,
} from '../../api/account'
import type { Notification, SavedSearch } from '../../api/client'
import { useMarkRead, useNotifications } from '../../api/notifications'
import { useLocked } from '../../api/plan'
import { LockedAction } from '../../components/Paywall'
import { Select } from '../../components/Select'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { listingsUrl } from '../../lib/nav'
import { DevicePush } from './DevicePush'

const WHEN = new Intl.DateTimeFormat('fr-FR', { dateStyle: 'medium', timeStyle: 'short' })
const KIND = {
  new_listing: { label: 'Nouvelle annonce', icon: BellRing },
  price_drop: { label: 'Baisse de prix', icon: TrendingDown },
  ai_pick: { label: 'Sélection IA', icon: Sparkles },
  gone: { label: 'Annonce retirée', icon: Archive },
} as const

function Item({ n, onOpen }: { n: Notification; onOpen: () => void }) {
  const kind = KIND[n.kind]
  const Icon = kind.icon
  return (
    <li
      className={`relative flex items-start gap-3 px-4 py-3 ${n.read ? '' : 'bg-panel-hover/60'}`}
    >
      <Icon size={16} aria-hidden="true" className="mt-0.5 shrink-0 text-accent-fg" />
      <div className="min-w-0 flex-1">
        <p className="text-xs text-muted">
          {kind.label} · {n.search_name} · {WHEN.format(new Date(n.created_at * 1000))}
          {!n.read && <span className="sr-only"> (non lue)</span>}
        </p>
        <Link
          to={`/annonces/${encodeURIComponent(n.listing_id)}`}
          onClick={onOpen}
          // Stretched over the row: the whole notification is the target, not its one line.
          className={`block truncate text-sm after:absolute after:inset-0 hover:underline ${n.read ? '' : 'font-semibold'}`}
        >
          {n.title || 'Annonce'}
        </Link>
        <p className="text-sm text-muted">{n.detail}</p>
      </div>
    </li>
  )
}

const SWITCHES: [Exclude<keyof AlertSwitches, 'watch_every_h'>, string][] = [
  ['alert_new', 'Nouvelles annonces'],
  ['alert_price_drop', 'Baisses de prix'],
  ['alert_email', 'Par e-mail'],
  ['watch', 'Veille IA'],
]

function SearchAlerts({ search }: { search: SavedSearch }) {
  const set = useSetAlerts()
  const locked = useLocked()
  const watching = search.alert_new || search.alert_price_drop
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
      <Link
        to={listingsUrl(search.query)}
        // Its own line on a phone: sharing one with the switches, it shrank to a letter.
        className="-my-1 min-w-0 basis-full truncate py-1 text-sm font-medium hover:underline sm:flex-1"
      >
        {search.name}
      </Link>
      {SWITCHES.filter(([field]) => field !== 'watch' || !locked).map(([field, label]) => (
        <label key={field} className="flex items-center gap-1.5 text-sm">
          <input
            type="checkbox"
            checked={!!search[field]}
            // E-mail and the veille only make sense for a search that is watched.
            disabled={
              set.isPending || (field !== 'alert_new' && field !== 'alert_price_drop' && !watching)
            }
            onChange={(e) => set.mutate({ id: search.id, body: { [field]: e.target.checked } })}
            aria-label={`${label} pour « ${search.name} »`}
          />
          {label}
        </label>
      ))}
      {locked && (
        <LockedAction className="flex items-center gap-1.5 text-sm hover:underline">
          Veille IA
        </LockedAction>
      )}
      {search.watch && (
        <Select
          value={search.watch_every_h}
          disabled={set.isPending}
          onChange={(e) =>
            set.mutate({
              id: search.id,
              body: { watch_every_h: Number(e.target.value) as typeof search.watch_every_h },
            })
          }
          aria-label={`Fréquence de la veille de « ${search.name} »`}
          className="rounded-md border border-line bg-bg px-2 py-1 text-sm"
        >
          {WATCH_EVERY.map(([hours, label]) => (
            <option key={hours} value={hours}>
              {label}
            </option>
          ))}
        </Select>
      )}
    </li>
  )
}

/** The favourites are always watched; only the e-mail is asked for. */
function FavoriteAlerts() {
  const settings = useAlertSettings()
  const set = useSetFavoritesEmail()
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
      <div className="min-w-0 basis-full sm:flex-1">
        <p className="text-sm font-medium">Favoris</p>
        <p className="text-xs text-muted">Baisses de prix et annonces retirées</p>
      </div>
      <label className="flex items-center gap-1.5 text-sm">
        <input
          type="checkbox"
          checked={settings.data?.favorites_email ?? false}
          disabled={!settings.isSuccess || set.isPending}
          onChange={(e) => set.mutate(e.target.checked)}
          aria-label="Par e-mail pour vos favoris"
        />
        Par e-mail
      </label>
    </li>
  )
}

/** « Notifications » : what your saved searches and favourites have to say, and their switches. */
export function NotificationsPage() {
  const notes = useNotifications()
  const read = useMarkRead()
  const searchQuery = useSearches()
  const searches = searchQuery.data ?? []
  const [unreadOnly, setUnreadOnly] = useState(false)
  const items = (notes.data?.items ?? []).filter((n) => !unreadOnly || !n.read)
  const unread = notes.data?.unread ?? 0
  return (
    <div className="workspace-page notifications-page">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Notifications</h1>
          <p className="mt-1 text-sm text-muted">
            Nouvelles annonces et baisses de prix de vos recherches sauvegardées, baisses de prix et
            retraits de vos favoris. Une alerte simple lit les annonces déjà indexées ; avec la
            veille IA, la recherche est relancée sur leboncoin au rythme choisi et seuls les 3 biens
            les plus intéressants vous sont notifiés.
          </p>
        </div>
        <button
          type="button"
          onClick={() => read.mutate(undefined)}
          disabled={unread === 0 || read.isPending}
          className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-sm hover:bg-panel-hover disabled:opacity-50"
        >
          <CheckCheck size={15} aria-hidden="true" /> Tout marquer comme lu
        </button>
      </div>
      <div className="notification-columns">
        <div>
          <div role="group" aria-label="Filtre" className="mt-6 flex gap-1 text-sm">
            {[
              [false, 'Toutes'],
              [true, `Non lues (${unread})`],
            ].map(([value, label]) => (
              <button
                key={String(value)}
                type="button"
                aria-pressed={unreadOnly === value}
                onClick={() => setUnreadOnly(value as boolean)}
                className="rounded-md px-3 py-1 aria-pressed:bg-panel-hover aria-pressed:font-medium"
              >
                {label}
              </button>
            ))}
          </div>
          {notes.isPending && (
            <SkeletonGroup
              label="Chargement des notifications…"
              className="mt-4 divide-y divide-line overflow-hidden rounded-xl border border-line bg-panel"
            >
              {[0, 1, 2].map((i) => (
                <div key={i} className="flex items-start gap-3 px-4 py-3">
                  <Skeleton className="mt-0.5 size-4 shrink-0" />
                  <div className="min-w-0 flex-1 space-y-2">
                    <Skeleton className="h-3 w-2/5" />
                    <Skeleton className="h-3.5 w-3/4" />
                    <Skeleton className="h-3 w-1/2" />
                  </div>
                </div>
              ))}
            </SkeletonGroup>
          )}
          {notes.isError && (
            <p role="alert" className="mt-4 text-sm">
              Les notifications ne se chargent pas.
            </p>
          )}
          {notes.isSuccess && items.length === 0 && (
            <p className="mt-4 text-sm text-muted">
              {unreadOnly ? 'Rien de non lu.' : 'Aucune notification pour l’instant.'}
            </p>
          )}
          {items.length > 0 && (
            <ul
              aria-label="Notifications"
              className="mt-4 divide-y divide-line overflow-hidden rounded-xl border border-line bg-panel"
            >
              {items.map((n) => (
                <Item key={n.id} n={n} onOpen={() => !n.read && read.mutate([n.id])} />
              ))}
            </ul>
          )}
        </div>
        <div>
          <DevicePush />
          <section aria-labelledby="alerts" className="mt-10">
            <h2 id="alerts" className="text-sm font-semibold text-muted">
              Vos alertes
            </h2>
            {searchQuery.isPending ? (
              <SkeletonGroup
                label="Chargement de vos alertes…"
                className="mt-3 divide-y divide-line rounded-xl border border-line bg-panel"
              >
                {[0, 1].map((i) => (
                  <div key={i} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-4 py-3">
                    <Skeleton className="h-3.5 w-40" />
                    {[0, 1, 2].map((j) => (
                      <Skeleton key={j} className="h-3.5 w-20" />
                    ))}
                  </div>
                ))}
              </SkeletonGroup>
            ) : (
              <>
                <ul className="mt-3 divide-y divide-line rounded-xl border border-line bg-panel">
                  <FavoriteAlerts />
                  {searches.map((s) => (
                    <SearchAlerts key={s.id} search={s} />
                  ))}
                </ul>
                {searches.length === 0 && (
                  <p className="mt-2 text-sm text-muted">
                    Sauvegardez une recherche depuis{' '}
                    <Link to="/annonces" className="text-accent-fg hover:underline">
                      les annonces
                    </Link>{' '}
                    pour être prévenu de ses nouveautés.
                  </p>
                )}
              </>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}
