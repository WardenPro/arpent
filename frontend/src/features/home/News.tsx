import { BellRing } from 'lucide-react'
import { Link } from 'react-router'
import { useNotifications } from '../../api/notifications'
import { formatCount } from '../../lib/format'

/** The latest alert, beside the greeting. Nothing new: nothing drawn, the bell is enough. */
export function News() {
  const { data } = useNotifications()
  const latest = data?.items[0]
  if (!latest) return null
  return (
    <section
      aria-label="Nouveautés"
      className="col-span-full row-start-2 flex max-w-full min-w-0 items-center justify-self-start gap-3 rounded-full border border-line bg-panel px-4 py-1 text-sm @5xl:max-w-1/2 @5xl:shrink-0"
    >
      <BellRing size={18} aria-hidden="true" className="shrink-0 text-accent-fg" />
      <Link
        to={`/annonces/${encodeURIComponent(latest.listing_id)}`}
        className="min-w-0 hover:underline"
      >
        <span className="block truncate font-medium">{latest.title || 'Annonce'}</span>
        <span className="block truncate text-xs text-muted">{latest.detail.split(' · ')[0]}</span>
      </Link>
      <Link
        to="/notifications"
        className="shrink-0 border-l border-line py-1.5 pl-3 text-xs text-muted hover:text-fg"
      >
        {data.unread > 0 ? formatCount(data.unread, 'non lue', 'non lues') : 'Tout voir'}
      </Link>
    </section>
  )
}
