import { SquarePen } from 'lucide-react'
import { Link } from 'react-router'
import { useChats } from '../../api/chats'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatDate } from '../../lib/format'
import { byPeriod } from '../../lib/periods'
import { MORE } from './Section'

const TIME = new Intl.DateTimeFormat('fr-FR', { hour: '2-digit', minute: '2-digit' })
/** Enough to pick up a recent one; the side bar unrolls them all. */
const SHOWN = 30

/**
 * The conversations by day, beside the question box. On a wide screen the card
 * is as tall as that box, whatever it holds, and its list scrolls inside.
 */
export function Conversations() {
  const query = useChats()
  const periods = byPeriod((query.data ?? []).slice(0, SHOWN))
  return (
    <section
      aria-labelledby="home-chats"
      className="relative min-w-0 rounded-2xl border border-line bg-panel"
    >
      <div className="flex max-h-96 flex-col p-5 @4xl:absolute @4xl:inset-0 @4xl:max-h-none @lg:p-6">
        <div className="flex items-baseline justify-between gap-2">
          <h2 id="home-chats" className="font-semibold tracking-tight">
            Conversations
          </h2>
          <Link to="/chat" className={`${MORE} flex items-center gap-1.5`}>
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
                <h3 className="sticky top-0 bg-panel py-1 text-xs font-medium text-muted">
                  {label}
                </h3>
                <ul aria-label={label}>
                  {items.map((c) => (
                    <li key={c.id}>
                      <Link
                        to={`/chat/${c.id}`}
                        className="-mx-2 flex items-center gap-3 rounded-lg px-2 py-2 text-sm hover:bg-panel-hover"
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
                    </li>
                  ))}
                </ul>
              </div>
            ))
          )}
        </div>
      </div>
    </section>
  )
}
