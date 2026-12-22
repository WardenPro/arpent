import { Link } from 'react-router'
import { imageUrl, type ListingCard } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import {
  describe,
  formatDay,
  formatPpsqm,
  formatPrice,
  opportunity,
  place,
  priceMove,
} from '../../lib/format'
import { DpeBadge } from '../listings/DpeBadge'
import { FavoriteButton } from '../listings/FavoriteButton'

// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const PHOTO = 'absolute inset-0 size-full object-cover'
// The link covers the whole ad, as on the explorer's cards; the heart stays above it.
const COVER =
  'after:absolute after:inset-0 after:rounded-xl group-hover:underline focus:outline-none focus-visible:after:ring-2 focus-visible:after:ring-accent'

function Photo({ card, className }: { card: ListingCard; className: string }) {
  const photo = card.images[0]
  return (
    // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
    <div className={`relative overflow-hidden rounded-xl bg-panel-hover ${className}`}>
      {photo ? (
        <SafePhoto src={imageUrl(photo)} alt="" seed={card.id} loading="lazy" className={PHOTO} />
      ) : (
        <PlaceholderPhoto seed={card.id} label="" className={PHOTO} />
      )}
      <DpeBadge value={card.dpe} className="absolute top-2 left-2 shadow" />
      <FavoriteButton card={card} className="absolute top-2 right-2 z-10" />
    </div>
  )
}

/** What sets an ad apart; a price that cannot be compared is never called a bargain. */
function flagOf(card: ListingCard): string | null {
  if (card.price_warning) return `${card.price_warning} · prix non comparable`
  const deal = card.kind === 'for_sale' ? opportunity(card.market?.decote_pct) : null
  return deal ?? (card.is_new ? 'Nouvelle annonce' : null)
}

function Price({ card }: { card: ListingCard }) {
  const ppsqm = card.kind === 'for_rent' ? null : formatPpsqm(card.price_per_sqm)
  return (
    <p className="truncate">
      <span className="font-semibold">{formatPrice(card.price, card.kind)}</span>
      {ppsqm && <span className="ml-2 text-xs text-muted">{ppsqm}</span>}
    </p>
  )
}

/** What it cost when its owner put it in their favourites, against today; nothing
 * when it did not move. */
function SinceKept({ card, kept }: { card: ListingCard; kept?: number | null }) {
  const move = priceMove(kept, card.price)
  if (!move) return null
  return (
    <p
      className={`truncate text-xs/5 font-medium ${move.down ? 'text-success-fg' : 'text-accent-fg'}`}
    >
      {move.amount} ({move.change}) depuis l’ajout
    </p>
  )
}

function Flag({ card }: { card: ListingCard }) {
  const flag = flagOf(card)
  // Stryker disable next-line ConditionalExpression: without a flag the line would be empty, and take no room
  if (!flag) return null
  const tone = card.price_warning ? 'text-accent-fg' : 'text-success-fg'
  return <p className={`truncate text-xs/5 font-medium ${tone}`}>{flag}</p>
}

interface TileProps {
  card: ListingCard
  described?: boolean
  /** A favourite's price on the day it was added. */
  kept?: number | null
}

/** One ad of a saved search: the photo takes the height its three lines of text leave. */
export function AdTile({ card, described = false, kept }: TileProps) {
  return (
    <article className="group relative flex min-h-0 min-w-0 flex-col">
      <Photo card={card} className="aspect-[4/3] @5xl:aspect-auto @5xl:min-h-0 @5xl:flex-1" />
      <div className="mt-2">
        <Price card={card} />
        <SinceKept card={card} kept={kept} />
        <Link to={`/annonces/${encodeURIComponent(card.id)}`} className={`text-sm ${COVER}`}>
          <span className="block truncate">{describe(card)}</span>
        </Link>
        {flagOf(card) ? (
          <Flag card={card} />
        ) : (
          <p className="truncate text-xs/5 text-muted">{place(card)}</p>
        )}
        {described && card.excerpt && (
          <p className="mt-1 line-clamp-3 text-xs/[1.15rem] text-fg/75">{card.excerpt}</p>
        )}
      </div>
    </article>
  )
}

interface RowProps {
  card: ListingCard
  alone: boolean
  /** Its price on the day it was added, and when the site last read it. */
  kept?: number | null
  checkedAt?: number | null
}

/** One favourite: the photo on the left, what it is and its description on the right. */
export function AdRow({ card, alone, kept, checkedAt }: RowProps) {
  const checked = checkedAt ? `prix vérifié le ${formatDay(checkedAt)}` : null
  return (
    <article className="group relative flex min-h-0 min-w-0 gap-4">
      <Photo card={card} className="min-h-32 w-2/5 shrink-0 @5xl:min-h-0" />
      <div className="min-w-0 flex-1 overflow-hidden">
        <Price card={card} />
        <SinceKept card={card} kept={kept} />
        <Link to={`/annonces/${encodeURIComponent(card.id)}`} className={`text-sm ${COVER}`}>
          <span className="block truncate">{describe(card)}</span>
        </Link>
        <p className="truncate text-xs/5 text-muted">
          {[place(card), checked].filter(Boolean).join(' · ')}
        </p>
        <Flag card={card} />
        {card.excerpt && (
          <p
            className={`mt-1 text-fg/75 ${alone ? 'line-clamp-6 text-sm' : 'line-clamp-3 text-xs/[1.15rem]'}`}
          >
            {card.excerpt}
          </p>
        )}
      </div>
    </article>
  )
}
