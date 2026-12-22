import { Link } from 'react-router'
import { imageUrl } from '../api/client'
import { formatPrice, priceMove } from '../lib/format'
import type { SavedListing } from '../api/client'
import { PlaceholderPhoto, SafePhoto } from './PlaceholderPhoto'
import { EmptyHint } from './SidebarSection'
import { useUnroll } from './useUnroll'

/** A recent view has no `price_now`: it shows the price of that visit. */
type Saved = SavedListing & { price_now?: number | null }

interface Props {
  items: Saved[]
  empty: string
}

/** « 285 000 € −5 % »: the price today, and how it moved since the heart was pressed. */
function PriceNow({ item }: { item: Saved }) {
  const move = priceMove(item.price, item.price_now)
  return (
    <span className="block truncate text-xs font-medium">
      {formatPrice(item.price_now ?? item.price, item.kind)}
      {move && (
        <span className={`ml-1.5 ${move.down ? 'text-success-fg' : 'text-accent-fg'}`}>
          {move.change}
          <span className="sr-only"> depuis l’ajout</span>
        </span>
      )}
    </span>
  )
}

/** Sidebar rows « vignette · prix · titre » for favourites and recent views: three, then « Voir plus ». */
export function SavedList({ items, empty }: Props) {
  const { shown, toggle } = useUnroll(items)
  if (items.length === 0) return <EmptyHint>{empty}</EmptyHint>
  return (
    <ul className="flex flex-col gap-0.5">
      {shown.map((item) => (
        <li key={item.id}>
          <Link
            to={`/annonces/${encodeURIComponent(item.id)}`}
            className="flex items-center gap-2 rounded-md px-2 py-1 hover:bg-panel-hover"
          >
            {/* The row is named by its text, so the thumbnail is decorative. */}
            {item.image ? (
              <SafePhoto
                src={imageUrl(item.image)}
                alt=""
                seed={item.id}
                loading="lazy"
                className="h-8 w-8 shrink-0 rounded object-cover"
              />
            ) : (
              <PlaceholderPhoto seed={item.id} label="" className="h-8 w-8 shrink-0 rounded" />
            )}
            <span className="min-w-0 flex-1">
              <PriceNow item={item} />
              <span className="block truncate text-xs text-muted">
                {item.title ?? item.city ?? 'Annonce'}
              </span>
            </span>
          </Link>
        </li>
      ))}
      {toggle}
    </ul>
  )
}
