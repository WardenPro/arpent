import { Link } from 'react-router'
import type { ListingCard } from '../../api/client'
import {
  describe,
  formatPpsqm,
  formatPrice,
  opportunity,
  place,
  sellerLabel,
} from '../../lib/format'
import { DpeBadge } from './DpeBadge'
import { FavoriteButton } from './FavoriteButton'
import { PhotoMosaic } from './PhotoMosaic'

/**
 * The explorer card of capture 3. The title link is stretched over the whole
 * card (`after:inset-0`) so the card is one click target, while the heart
 * stays a separate button above it — nesting a button in a link is invalid
 * and unreachable by keyboard.
 */
export function ListingCardView({ card }: { card: ListingCard }) {
  const ppsqm = card.kind === 'for_rent' ? null : formatPpsqm(card.price_per_sqm)
  const deal = card.kind === 'for_sale' ? opportunity(card.market?.decote_pct) : null
  const seller = sellerLabel(card.seller_kind)
  return (
    <article className="group relative flex flex-col overflow-hidden rounded-xl border border-line bg-panel transition-colors hover:border-muted/50">
      <div className="relative h-52">
        <PhotoMosaic images={card.images} title={card.title} seed={card.id} />
        <DpeBadge value={card.dpe} className="absolute top-2 left-2 shadow" />
        <FavoriteButton card={card} className="absolute top-2 right-2 z-10" />
      </div>
      <div className="flex flex-1 flex-col gap-1 p-3">
        <div className="flex items-baseline gap-2">
          <span className="text-lg font-semibold">{formatPrice(card.price, card.kind)}</span>
          {ppsqm && <span className="text-sm text-muted">{ppsqm}</span>}
        </div>
        <h2 className="text-sm font-normal">
          <Link
            to={`/annonces/${encodeURIComponent(card.id)}`}
            className="after:absolute after:inset-0 focus:outline-none"
          >
            {describe(card)}
          </Link>
        </h2>
        <p className="text-sm text-muted">{place(card)}</p>
        {(deal || card.is_new) && (
          <div className="mt-1 flex flex-wrap gap-1.5">
            {deal && <Badge>{deal}</Badge>}
            {card.is_new && <Badge>Nouvelle annonce</Badge>}
          </div>
        )}
        {card.excerpt && <p className="mt-1 line-clamp-3 text-sm text-fg/75">{card.excerpt}</p>}
        {seller && <p className="mt-auto pt-2 text-xs text-muted">{seller}</p>}
      </div>
    </article>
  )
}

function Badge({ children }: { children: string }) {
  return (
    <span className="rounded-full bg-success/15 px-2 py-0.5 text-xs font-medium text-success-fg">
      {children}
    </span>
  )
}

export function ListingCardSkeleton() {
  return (
    <div
      aria-hidden
      className="animate-pulse overflow-hidden rounded-xl border border-line bg-panel"
    >
      <div className="h-52 bg-panel-hover" />
      <div className="space-y-2 p-3">
        <div className="h-5 w-1/3 rounded bg-panel-hover" />
        <div className="h-4 w-2/3 rounded bg-panel-hover" />
        <div className="h-4 w-1/2 rounded bg-panel-hover" />
      </div>
    </div>
  )
}
