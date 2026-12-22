import { Link } from 'react-router'
import { imageUrl, type Favorite, type ListingCard } from '../../api/client'
import { PlaceholderPhoto, SafePhoto } from '../../components/PlaceholderPhoto'
import { describe, formatDate, formatPpsqm, formatPrice, marketGap, place } from '../../lib/format'
import { DpeBadge } from '../listings/DpeBadge'
import { FavoriteButton } from '../listings/FavoriteButton'
import { SinceKept } from '../listings/SinceKept'
import { Tracking } from './Tracking'

/** What the card stands on: the ad as it is, an ad that left the site, or only what the heart kept. */
export type Known = 'listed' | 'loading' | 'missing'

// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const PHOTO = 'absolute inset-0 size-full object-cover'
/** Greyed: the ad has left the site. */
const GONE = `${PHOTO} opacity-50 grayscale`

export function FavoriteCard({
  favorite,
  card,
  known,
  compared,
  onCompare,
  blocked,
}: {
  favorite: Favorite
  card: ListingCard
  known: Known
  compared: boolean
  /** Absent for an ad that compares with nothing. */
  onCompare?: (on: boolean) => void
  /** Why it cannot join the ads already chosen. */
  blocked?: string | null
}) {
  // The snapshot has no surface to describe: the ad's own title says more.
  const name = known === 'listed' ? describe(card) : (card.title ?? describe(card))
  const url = `/annonces/${encodeURIComponent(card.id)}`
  const photo = card.images[0]
  const ppsqm = card.kind === 'for_rent' ? null : formatPpsqm(card.price_per_sqm)
  return (
    <article className="@container flex min-w-0 flex-col gap-3 rounded-xl border border-line bg-panel p-3">
      <div className="flex gap-3">
        <div className="relative aspect-[4/3] w-32 shrink-0 self-start overflow-hidden rounded-lg bg-panel-hover @md:w-48">
          {/* The title beside it is the link one reaches with the keyboard. */}
          <Link to={url} tabIndex={-1} aria-hidden>
            {photo ? (
              <SafePhoto
                src={imageUrl(photo)}
                alt=""
                seed={card.id}
                loading="lazy"
                className={card.removed_at ? GONE : PHOTO}
              />
            ) : (
              <PlaceholderPhoto seed={card.id} label="" className={PHOTO} />
            )}
          </Link>
          <DpeBadge value={card.dpe} className="absolute top-2 left-2 shadow" />
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex items-start justify-between gap-2">
            <p>
              <span className="text-lg font-semibold">{formatPrice(card.price, card.kind)}</span>
              {
                // Stryker disable next-line LogicalOperator: the look only, the same figure without its muted style
                ppsqm && <span className="ml-2 inline-block text-sm text-muted">{ppsqm}</span>
              }
            </p>
            <FavoriteButton card={card} className="shrink-0 bg-panel-hover text-fg" />
          </div>
          <SinceKept card={card} kept={favorite.price} className="text-sm" />
          <h3 className="text-sm">
            <Link to={url} className="hover:underline">
              {name}
            </Link>
          </h3>
          <p className="text-sm text-muted">{place(card)}</p>
          <Standing card={card} known={known} />
          {onCompare && (
            <label
              // Stryker disable next-line StringLiteral: the look only, the box itself says it is disabled
              className={`mt-auto flex w-fit flex-wrap items-center gap-x-2 pt-1 text-sm ${blocked ? 'text-muted' : ''}`}
            >
              <input
                type="checkbox"
                checked={compared}
                disabled={Boolean(blocked)}
                onChange={(e) => onCompare(e.target.checked)}
                className="size-4 accent-accent"
              />
              <span>
                Comparer<span className="sr-only"> : {name}</span>
              </span>
              {blocked && <span className="text-xs">({blocked})</span>}
            </label>
          )}
        </div>
      </div>
      <Tracking favorite={favorite} name={name} />
    </article>
  )
}

/** Gone from the site, or where its price stands: one line, and the reason when there is no figure. */
function Standing({ card, known }: { card: ListingCard; known: Known }) {
  if (card.removed_at)
    return (
      <p className="text-sm font-medium text-accent-fg">
        Annonce retirée le {formatDate(card.removed_at)}
      </p>
    )
  if (known === 'missing')
    return (
      <p className="text-sm font-medium text-accent-fg">
        Annonce retirée ou introuvable. Prix et photo du jour de l’ajout.
      </p>
    )
  if (card.price_warning)
    return (
      <p className="text-sm font-medium text-accent-fg">
        {card.price_warning} · prix non comparable
      </p>
    )
  if (known === 'loading' || card.kind !== 'for_sale') return null
  const decote = card.market?.decote_pct
  const gap = marketGap(decote)
  if (!gap) return <p className="text-sm text-muted">Écart au marché non calculé</p>
  const tone = decote! > 0 ? 'text-success-fg' : 'text-muted'
  return <p className={`text-sm font-medium ${tone}`}>{gap}</p>
}
