import { forwardRef } from 'react'
import { Link } from 'react-router'
import { imageUrl, type ListingCard } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { formatPpsqm, formatPrice, headline, shortFacts, type SchoolLevel } from '../../lib/format'
import { FurnishedTag } from './FurnishedTag'
import { ProximityLine } from './ProximityLine'

interface Props {
  card: ListingCard
  /** Hovered here or selected on the map: the grey background of the mockup. */
  active: boolean
  /** Picked on the map (a pin click): also said to screen readers. */
  selected?: boolean
  onHover?: (id: string | null) => void
  /** The school level searched for: its distance instead of the nearest école. */
  schoolLevel?: SchoolLevel | null
}

/**
 * One row of the map view's column: the photo on the left, price, €/m²,
 * « Maison à vendre » and where. The whole row is the link to the ad, as on
 * the explorer's big cards; hovering or focusing it lights its pin up.
 */
export const CompactCard = forwardRef<HTMLElement, Props>(function CompactCard(
  { card, active, selected = false, onHover, schoolLevel },
  ref,
) {
  const ppsqm = card.kind === 'for_rent' ? null : formatPpsqm(card.price_per_sqm)
  const photo = card.images[0]
  return (
    <article
      ref={ref}
      data-active={active || undefined}
      onMouseEnter={() => onHover?.(card.id)}
      onMouseLeave={() => onHover?.(null)}
      onFocus={() => onHover?.(card.id)}
      onBlur={() => onHover?.(null)}
      className={`relative flex gap-3 rounded-xl p-2 transition-colors ${
        active ? 'bg-panel-hover' : 'hover:bg-panel-hover'
      } ${selected ? 'ring-2 ring-accent-strong/60' : ''}`}
    >
      <div className="h-[85px] w-[110px] shrink-0 overflow-hidden rounded-lg">
        {photo ? (
          <SafePhoto
            src={imageUrl(photo)}
            alt=""
            seed={card.id}
            loading="lazy"
            className="h-full w-full bg-panel-hover object-cover"
          />
        ) : (
          <PlaceholderPhoto seed={card.id} label="" className="h-full w-full" />
        )}
      </div>
      <div className="flex min-w-0 flex-col justify-center gap-0.5">
        <p className="flex flex-wrap items-baseline gap-x-2">
          <span className="font-semibold">{formatPrice(card.price, card.kind)}</span>
          {ppsqm && <span className="text-sm text-muted">{ppsqm}</span>}
          {card.kind === 'for_rent' && <FurnishedTag furnished={card.furnished} />}
        </p>
        {card.price_warning && (
          <span className="text-xs font-medium text-accent-fg">
            {card.price_warning} · prix non comparable
          </span>
        )}
        <h3 className="text-sm font-normal">
          <Link
            to={`/annonces/${encodeURIComponent(card.id)}`}
            aria-current={selected ? 'true' : undefined}
            className="after:absolute after:inset-0 after:rounded-xl focus:outline-none focus-visible:after:ring-2 focus-visible:after:ring-accent"
          >
            {headline(card)}
          </Link>
        </h3>
        <p className="truncate text-sm text-muted">{shortFacts(card)}</p>
        <ProximityLine proximity={card.proximity} schoolLevel={schoolLevel} className="text-xs" />
      </div>
    </article>
  )
})
