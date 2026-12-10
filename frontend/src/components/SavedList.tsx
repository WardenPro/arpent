import { Link } from 'react-router'
import { imageUrl } from '../api/client'
import { formatPrice } from '../lib/format'
import type { SavedListing } from '../api/client'
import { PlaceholderPhoto, SafePhoto } from './PlaceholderPhoto'
import { EmptyHint } from './SidebarSection'
import { useUnroll } from './useUnroll'

interface Props {
  items: SavedListing[]
  empty: string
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
              <span className="block text-xs font-medium">
                {formatPrice(item.price, item.kind)}
              </span>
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
