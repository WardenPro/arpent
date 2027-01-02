import { Bell, BellOff, Check, Heart, type LucideIcon } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router'
import {
  useDeleteSearch,
  useFavorites,
  useSaveSearch,
  useSearches,
  useSetAlerts,
  useToggleFavorite,
  useTrackFavorite,
} from '../../api/account'
import type { ActionBlock, AlertState } from '../../api/chats'
import type { Favorite } from '../../api/client'
import { formatPrice } from '../../lib/format'
import { listingsUrl, NOTIFICATIONS } from '../../lib/nav'
import { chipsFromFilters, filtersFromParams } from '../../lib/searchParams'
import { hasTracking } from '../../lib/tracking'
import { useListingOrigin } from '../listings/opener'

type FavoriteAction = Extract<ActionBlock, { listing: unknown }>
type SaveAction = Extract<ActionBlock, { action: 'save_search' }>
type AlertsAction = Extract<ActionBlock, { action: 'set_alerts' }>

/** What the card says of the account now, and the one thing to do about it. */
interface View {
  title: string
  /** The change is in place: a check, and « Annuler » rather than a question. */
  inPlace?: boolean
  /** Its alerts, when they add to the title. */
  detail?: string
  button?: { label: string; run: () => void }
}

const ALWAYS = { refetchOnMount: 'always' } as const
// Stryker disable StringLiteral: the look only, no behaviour hangs on it
const LINK = 'text-accent-fg underline-offset-2 hover:underline'
const UNDO = 'border border-line hover:bg-panel-hover'
const CONFIRM = 'bg-accent-strong font-medium text-white hover:bg-accent-hover'
// Stryker restore StringLiteral

/**
 * What the assistant did on the person's account (`assistant/actions.py`): the
 * change, a link to it, and « Annuler », which undoes it. Taking away is only
 * proposed: the button does it.
 *
 * The block says what was done when it was written; the account may have
 * changed since (undone here, or elsewhere). So the card reads the favourites
 * or the searches as they are now, and offers only what still makes sense.
 */
export function ActionBlockView({ block }: { block: ActionBlock }) {
  switch (block.action) {
    case 'save_search':
      return <SavedSearchCard block={block} />
    case 'set_alerts':
      return <AlertsCard block={block} />
    default:
      return <FavoriteCard block={block} />
  }
}

function FavoriteCard({ block }: { block: FavoriteAction }) {
  const favorites = useFavorites(ALWAYS)
  const toggle = useToggleFavorite()
  const track = useTrackFavorite(block.listing.id)
  // What was written on the favourite taken away here: « Annuler » puts it back too.
  const [removed, setRemoved] = useState<Favorite>()
  const origin = useListingOrigin()
  const { listing } = block
  const adding = block.action === 'add_favorite'
  const read = favorites.isFetchedAfterMount && favorites.data
  // Until the account is read, the block's own word: what is kept if it added,
  // what is still there if it only proposes to take it away.
  const favorite = read ? read.find((f) => f.id === listing.id) : undefined
  const kept = read ? favorite !== undefined : adding === block.done
  const tracked = favorite !== undefined && hasTracking(favorite)
  // The block's price is the one it was kept at: today's, when it is known.
  const price = (favorite ?? removed)?.price_now ?? listing.price
  const set = (on: boolean) => () => toggle.mutate({ card: listing, on })
  const takeAway = () => {
    setRemoved(favorite)
    toggle.mutate({ card: listing, on: false })
  }
  const putBack = () => {
    toggle.mutate({ card: { ...listing, price: removed?.price ?? listing.price }, on: true })
    // Written after the heart, in the order asked (`FAVORITE_WRITES`).
    if (removed)
      track.mutate({
        stage: removed.stage,
        note: removed.note,
        visit_at: removed.visit_at,
        offer_amount: removed.offer_amount,
      })
  }
  let view: View
  // Written on since: undoing would lose that.
  if (adding && tracked) view = { title: 'Ajoutée à vos favoris, suivie depuis', inPlace: true }
  else if (adding && kept)
    view = {
      title: 'Ajoutée à vos favoris',
      inPlace: true,
      button: { label: 'Annuler', run: set(false) },
    }
  else if (adding && block.done) view = { title: 'Cette annonce n’est plus dans vos favoris' }
  else if (adding)
    view = {
      title: 'Ajouter cette annonce à vos favoris ?',
      button: { label: 'Ajouter', run: set(true) },
    }
  else if (kept)
    view = {
      title: 'Retirer cette annonce de vos favoris ?',
      detail: tracked
        ? 'Votre suivi de ce bien (note, date de visite, offre) sera supprimé avec elle.'
        : undefined,
      button: { label: 'Retirer', run: takeAway },
    }
  else
    view = {
      title: 'Retirée de vos favoris',
      inPlace: true,
      button: { label: 'Annuler', run: putBack },
    }
  return (
    <Card
      icon={Heart}
      view={view}
      ready={!!read}
      unread={favorites.isError}
      change={track.isError ? track : toggle}
      name={listing.title ?? 'Annonce'}
      about={[formatPrice(price, listing.kind), listing.city].filter(Boolean).join(' · ')}
    >
      <Link to={`/annonces/${encodeURIComponent(listing.id)}`} state={origin} className={LINK}>
        Voir l’annonce
      </Link>
    </Card>
  )
}

function SavedSearchCard({ block }: { block: SaveAction }) {
  const searches = useSearches(ALWAYS)
  const save = useSaveSearch()
  const remove = useDeleteSearch()
  const { search, after } = block
  const read = searches.isFetchedAfterMount && searches.data
  // Only proposed, it has no id: once confirmed, the same query is it.
  const row = read && read.find((s) => (search.id ? s.id === search.id : s.query === search.query))
  const alerts = watching(after)
  let view: View
  if (row ? same(row, after) && !row.watch : !read && block.done)
    view = {
      title: alerts ? 'Alerte créée' : 'Recherche enregistrée',
      inPlace: true,
      detail: said(after),
      button: { label: 'Annuler', run: () => row && remove.mutate(row.id) },
    }
  // Its veille or its alerts were set since: undoing would lose that.
  else if (row)
    view = {
      title: 'Recherche enregistrée, réglée depuis',
      inPlace: true,
      detail: said(row),
    }
  else if (block.done) view = { title: 'Cette recherche n’est plus enregistrée' }
  else
    view = {
      title: alerts ? 'Créer cette alerte ?' : 'Enregistrer cette recherche ?',
      detail: said(after),
      button: {
        label: alerts ? 'Créer l’alerte' : 'Enregistrer',
        run: () =>
          save.mutate({
            name: search.name,
            query: search.query,
            ...after,
            // The paid veille is never switched on from the chat.
            watch: false,
            watch_every_h: 24,
          }),
      },
    }
  return (
    <Card
      icon={Bell}
      view={view}
      ready={!!read}
      unread={searches.isError}
      change={remove.isIdle ? save : remove}
      name={search.name}
      about={criteria(search.query)}
    >
      <SearchLinks query={search.query} />
    </Card>
  )
}

function AlertsCard({ block }: { block: AlertsAction }) {
  const searches = useSearches(ALWAYS)
  const set = useSetAlerts()
  const { search, before, after } = block
  const read = searches.isFetchedAfterMount && searches.data
  const row = read ? read.find((s) => s.id === search.id) : block.done ? after : before
  const put = (body: AlertState) => () => set.mutate({ id: search.id, body })
  let view: View
  if (!row) view = { title: 'Cette recherche n’est plus enregistrée' }
  else if (same(row, after))
    view = {
      title: watching(after) ? 'Alertes réglées' : 'Alertes coupées',
      inPlace: true,
      detail: said(after),
      button: { label: 'Annuler', run: put(before) },
    }
  else if (!same(row, before)) view = { title: 'Alertes modifiées depuis', detail: said(row) }
  else if (block.done) view = { title: 'Alertes remises comme avant', detail: said(before) }
  else
    view = {
      title: watching(after) ? 'Changer ces alertes ?' : 'Couper ces alertes ?',
      detail: `Aujourd’hui : ${list(before)} · ensuite : ${list(after)}`,
      button: { label: watching(after) ? 'Changer' : 'Couper', run: put(after) },
    }
  return (
    <Card
      icon={watching(after) ? Bell : BellOff}
      view={view}
      ready={!!read}
      unread={searches.isError}
      change={set}
      name={search.name}
      about={criteria(search.query)}
    >
      <SearchLinks query={search.query} />
    </Card>
  )
}

function SearchLinks({ query }: { query: string }) {
  return (
    <>
      <Link to={listingsUrl(query)} className={LINK}>
        Voir la recherche
      </Link>
      <Link to={NOTIFICATIONS.to} className={LINK}>
        Gérer les alertes
      </Link>
    </>
  )
}

interface CardProps {
  icon: LucideIcon
  view: View
  /** The account was read: the button knows what it changes. */
  ready: boolean
  unread: boolean
  change: { isPending: boolean; error: Error | null }
  name: string
  about: string
  children: ReactNode
}

function Card({ icon: Icon, view, ready, unread, change, name, about, children }: CardProps) {
  const { title, inPlace, detail, button } = view
  return (
    // A group, not a region: several cards about one ad must not each be a landmark.
    <div
      role="group"
      aria-label={`Action : ${name}`}
      className="flex max-w-xl gap-3 rounded-xl border border-line bg-panel p-3 text-sm"
    >
      <Icon size={18} aria-hidden="true" className="mt-0.5 shrink-0 text-accent-fg" />
      <div className="min-w-0 flex-1">
        <p role="status" className="flex items-center gap-1.5 font-semibold">
          {title}
          {inPlace && <Check size={16} aria-hidden="true" className="shrink-0 text-success-fg" />}
        </p>
        <p className="mt-0.5 break-words">{name}</p>
        <p className="text-xs text-muted">{about}</p>
        {detail && <p className="text-xs text-muted">{detail}</p>}
        <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
          {button && (
            <button
              type="button"
              disabled={!ready || change.isPending}
              onClick={button.run}
              // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
              className={`rounded-md px-3 py-1.5 disabled:opacity-60 ${inPlace ? UNDO : CONFIRM}`}
            >
              {button.label}
            </button>
          )}
          {children}
        </div>
        {(change.error || unread) && (
          <p role="alert" className="mt-2 text-xs text-danger-fg">
            {change.error
              ? `Rien n’a changé : ${change.error.message}`
              : 'Votre compte n’a pas pu être relu : rechargez la page.'}
          </p>
        )}
      </div>
    </div>
  )
}

const watching = (a: AlertState) => a.alert_new || a.alert_price_drop

const same = (a: AlertState, b: AlertState) =>
  a.alert_new === b.alert_new &&
  a.alert_price_drop === b.alert_price_drop &&
  a.alert_email === b.alert_email

function list(a: AlertState): string {
  const on = [a.alert_new && 'nouvelles annonces', a.alert_price_drop && 'baisses de prix']
  return (
    [...on, a.alert_email && watching(a) && 'par e-mail aussi'].filter(Boolean).join(', ') ||
    'aucune alerte'
  )
}

const said = (a: AlertState) => (watching(a) ? `Alertes : ${list(a)}` : 'Sans alerte')

/** « Vente · Appartement · La Ciotat · Vue mer »: exactly what is watched. */
function criteria(query: string): string {
  const filters = filtersFromParams(new URLSearchParams(query))
  return [
    filters.kind === 'for_rent' ? 'Location' : 'Vente',
    ...chipsFromFilters(filters).map((c) => c.label),
  ].join(' · ')
}
