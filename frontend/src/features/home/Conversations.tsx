import { SquarePen } from 'lucide-react'
import { Link } from 'react-router'
import { useChats } from '../../api/chats'
import { DeleteChat } from '../../components/DeleteChat'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatDate } from '../../lib/format'
import { byPeriod } from '../../lib/periods'
import { BLOCK } from './Section'

const TIME = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit' })
/** Enough to pick up a recent one; the side bar unrolls them all. */
const SHOWN = 30
/** About eight rows and their day headings fit beside the question on a laptop. */
const SHORT_LIST = 8

/**
 * The conversations by day, beside the question box. The card never outgrows
 * its place: its list scrolls inside.
 */
export function Conversations() {
  const query = useChats()
  // Stryker disable next-line ArrayDeclaration: nothing reads the list before it is loaded
  const chats = (query.data ?? []).slice(0, SHOWN)
  const periods = byPeriod(chats)
  return (
    <section
      aria-labelledby="home-chats"
      data-many-chats={chats.length > SHORT_LIST}
      // Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
      className={`${BLOCK} max-h-96 @5xl:max-h-none`}
    >
      <div className="flex items-baseline justify-between gap-2">
        <h2 id="home-chats" className="font-semibold tracking-tight">
          Conversations
        </h2>
        <Link
          to="/chat"
          className="-my-2 flex shrink-0 items-center gap-1.5 py-2 text-sm text-muted hover:text-fg"
        >
          <SquarePen size={14} aria-hidden="true" />
          Nouveau chat
        </Link>
      </div>
      <div className="-mx-2 mt-3 min-h-0 flex-1 overflow-y-auto px-2">
        {query.isPending ? (
          <SkeletonGroup label="Chargement des conversations…" className="space-y-4 py-2">
            {[0, 1, 2, 3].map((i) => (
              <div key={i} className="flex gap-4">
                <Skeleton className="h-4 flex-1" />
                <Skeleton className="h-4 w-12" />
              </div>
            ))}
          </SkeletonGroup>
        ) : query.isError ? (
          <p className="text-sm text-muted">Conversations indisponibles.</p>
        ) : periods.length === 0 ? (
          <p className="text-sm text-muted">Aucune conversation pour l’instant.</p>
        ) : (
          periods.map(({ label, items }) => (
            <div key={label} className="mb-3">
              <h3 className="sticky top-0 bg-panel py-1 text-xs font-medium text-muted">{label}</h3>
              <ul aria-label={label}>
                {items.map((c) => (
                  <li
                    key={c.id}
                    className="-mx-2 flex items-center rounded-lg pr-1 hover:bg-panel-hover"
                  >
                    <Link
                      to={`/chat/${c.id}`}
                      className="flex min-w-0 flex-1 items-center gap-3 rounded-lg px-2 py-2 text-sm"
                    >
                      {c.pending && (
                        <span
                          role="img"
                          aria-label="Réponse en cours"
                          title="Réponse en cours"
                          className="size-2 shrink-0 animate-pulse rounded-full bg-accent"
                        />
                      )}
                      <span className="min-w-0 flex-1 truncate">{c.title}</span>
                      <span className="shrink-0 text-xs text-muted">
                        {label === 'Aujourd’hui' || label === 'Hier'
                          ? TIME.format(new Date(c.updated_at * 1000))
                          : formatDate(c.updated_at)}
                      </span>
                    </Link>
                    <DeleteChat chat={c} />
                  </li>
                ))}
              </ul>
            </div>
          ))
        )}
      </div>
    </section>
  )
}
