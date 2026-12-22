import { Link } from 'react-router'
import { imageUrl, type ListingCard } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { describe, formatPpsqm, formatPrice, opportunity, place } from '../../lib/format'
import { useNarrowScreen } from '../../lib/useNarrowScreen'
import { DpeBadge } from '../listings/DpeBadge'
import { FavoriteButton } from '../listings/FavoriteButton'
import { SWIPE } from './Section'

// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const PHOTO = 'absolute inset-0 size-full object-cover'
// The link covers the whole ad, as on the explorer's cards; the heart stays above it.
const COVER =
  'after:absolute after:inset-0 after:rounded-xl group-hover:underline focus:outline-none focus-visible:after:ring-2 focus-visible:after:ring-accent'

/** The first `count` photos side by side, or a stand-in when there is none. */
function Photos({ card, count }: { card: ListingCard; count: number }) {
  const photos = card.images.slice(0, count)
  return (
    <div
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      className={`relative flex gap-1 overflow-hidden rounded-xl bg-panel-hover @5xl:aspect-auto @5xl:min-h-0 @5xl:flex-1 ${count > 1 ? 'aspect-video' : 'aspect-[4/3]'}`}
    >
      {photos.map((photo) => (
        <div key={photo} className="relative flex-1">
          <SafePhoto src={imageUrl(photo)} alt="" seed={card.id} loading="lazy" className={PHOTO} />
        </div>
      ))}
      {photos.length === 0 && <PlaceholderPhoto seed={card.id} label="" className={PHOTO} />}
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

function Flag({ card }: { card: ListingCard }) {
  const flag = flagOf(card)
  // Stryker disable next-line ConditionalExpression: without a flag the line would be empty, and take no room
  if (!flag) return null
  const tone = card.price_warning ? 'text-accent-fg' : 'text-success-fg'
  return <p className={`truncate text-xs/5 font-medium ${tone}`}>{flag}</p>
}

/** One ad: the photos take the height its lines of text leave. */
function AdTile({
  card,
  photos,
  described,
}: {
  card: ListingCard
  photos: number
  described: boolean
}) {
  // Some ads come without a description: their own title says the most.
  const text = card.excerpt || card.title
  return (
    <article className="group relative flex min-h-0 min-w-0 flex-col">
      <Photos card={card} count={photos} />
      <div className="mt-2">
        <Price card={card} />
        <Link to={`/annonces/${encodeURIComponent(card.id)}`} className={`text-sm ${COVER}`}>
          <span className="block truncate">{describe(card)}</span>
        </Link>
        {/* A favourite says where it is even when it is a bargain. */}
        {(described || !flagOf(card)) && (
          <p className="truncate text-xs/5 text-muted">{place(card)}</p>
        )}
        <Flag card={card} />
        {described && text && (
          <p className="mt-1 line-clamp-3 text-xs/[1.15rem] text-fg/75">{text}</p>
        )}
      </div>
    </article>
  )
}

const COLUMNS = ['grid-cols-1', 'grid-cols-2', 'grid-cols-3']

/** The columns of a block for `total` ads, of the `room` it has: never an empty one. */
function columnsFor(total: number, room: number) {
  return `grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)] gap-4 ${COLUMNS[Math.min(total, room) - 1]}`
}

/**
 * The ads of a block. Fewer than it has room for: they widen to fill it, and
 * one alone shows several of its photos. On a phone, a row to swipe.
 */
export function Ads({
  cards,
  room,
  described = false,
}: {
  cards: ListingCard[]
  room: number
  described?: boolean
}) {
  const phone = useNarrowScreen()
  return (
    <div className={phone ? SWIPE : columnsFor(cards.length, room)}>
      {cards.map((card) => (
        <AdTile
          key={card.id}
          card={card}
          photos={cards.length === 1 && !phone ? room : 1}
          described={described}
        />
      ))}
    </div>
  )
}

/** Its stand-in while the ads load. */
export function AdsSkeleton({ label, room }: { label: string; room: number }) {
  const phone = useNarrowScreen()
  return (
    <SkeletonGroup label={label} className={phone ? SWIPE : columnsFor(room, room)}>
      {Array.from({ length: room }, (_, i) => (
        <div key={i} className="flex flex-col gap-2">
          <Skeleton className="aspect-[4/3] @5xl:aspect-auto @5xl:flex-1" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-4 w-4/5" />
        </div>
      ))}
    </SkeletonGroup>
  )
}
