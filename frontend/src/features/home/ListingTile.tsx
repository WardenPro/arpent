import { Link } from 'react-router'
import { imageUrl, type ListingCard } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { describe, formatPpsqm, formatPrice, opportunity, place } from '../../lib/format'
import { DpeBadge } from '../listings/DpeBadge'
import { FavoriteButton } from '../listings/FavoriteButton'

const PHOTO = 'aspect-[4/3] w-full rounded-xl bg-panel-hover object-cover'

/**
 * One ad of a saved search: a single photo and what decides to open it. As on
 * the explorer's cards, the link covers the tile and the heart stays above it.
 */
export function ListingTile({ card }: { card: ListingCard }) {
  const photo = card.images[0]
  const ppsqm = card.kind === 'for_rent' ? null : formatPpsqm(card.price_per_sqm)
  const deal = card.kind === 'for_sale' ? opportunity(card.market?.decote_pct) : null
  const flag = card.price_warning
    ? `${card.price_warning} · prix non comparable`
    : (deal ?? (card.is_new ? 'Nouvelle annonce' : null))
  return (
    <article className="group relative min-w-0 rounded-xl">
      <div className="relative">
        {photo ? (
          <SafePhoto src={imageUrl(photo)} alt="" seed={card.id} loading="lazy" className={PHOTO} />
        ) : (
          <PlaceholderPhoto seed={card.id} label="" className={PHOTO} />
        )}
        <DpeBadge value={card.dpe} className="absolute top-2 left-2 shadow" />
        <FavoriteButton card={card} className="absolute top-2 right-2 z-10" />
      </div>
      <p className="mt-2.5 flex flex-wrap items-baseline gap-x-2">
        <span className="font-semibold">{formatPrice(card.price, card.kind)}</span>
        {ppsqm && <span className="text-xs text-muted">{ppsqm}</span>}
      </p>
      <Link
        to={`/annonces/${encodeURIComponent(card.id)}`}
        className="block text-sm group-hover:underline after:absolute after:inset-0 after:rounded-xl focus:outline-none focus-visible:after:ring-2 focus-visible:after:ring-accent"
      >
        {describe(card)}
      </Link>
      <p className="truncate text-sm text-muted">{place(card)}</p>
      {flag && (
        <p
          className={`mt-1 text-xs font-medium ${card.price_warning ? 'text-accent-fg' : 'text-success-fg'}`}
        >
          {flag}
        </p>
      )}
    </article>
  )
}
