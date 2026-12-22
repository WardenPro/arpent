import { startTransition, useOptimistic } from 'react'
import { Link, useSearchParams } from 'react-router'
import { cardOf, useFavorites } from '../../api/account'
import type { Favorite, ListingCard } from '../../api/client'
import { useFavoriteCards } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { comparable, compareUrl, MAX_COMPARED, MIN_COMPARED, readIds } from '../../lib/comparison'
import { formatCount } from '../../lib/format'
import { STAGES } from '../../lib/tracking'
import { FavoriteCard } from './FavoriteCard'

// Everything in one grid: a favourite that changes stage is moved, not drawn
// anew, and the keyboard stays on the field that moved it.
// Stryker disable next-line StringLiteral: the look only, no behaviour hangs on it
const GRID = 'mt-5 grid grid-cols-1 gap-4 @4xl/workspace:grid-cols-2'

/**
 * `/favoris` — the purchase project: every favourite by stage, with its note,
 * its visit and its offer, and two to four of them chosen to be compared. The
 * stage shown and the ads chosen are in the URL.
 */
export function FavoritesPage() {
  const query = useFavorites()
  const favorites = query.data ?? []
  const found = useFavoriteCards(favorites.map((f) => f.id))
  const cards = new Map(found.data?.map((c) => [c.id, c]))
  const [address, setAddress] = useSearchParams()
  // The router changes the address in a transition: without this, a box would
  // show its tick a moment late, and a second quick one would undo the first.
  const [params, show] = useOptimistic(address)

  const stage = STAGES.find(([key]) => key === params.get('etape'))?.[0] ?? null
  const shown = stage ? favorites.filter((f) => f.stage === stage) : favorites
  const cardFor = (f: Favorite): ListingCard => cards.get(f.id) ?? cardOf(f)

  // Only favourites, and all of one kind: a URL can name anything.
  const named = readIds(params.get('choix')).flatMap(
    (id) => favorites.find((f) => f.id === id) ?? [],
  )
  const kind = named.map((f) => cardFor(f).kind).find(comparable)
  const chosen = named
    .filter((f) => cardFor(f).kind === kind)
    .slice(0, MAX_COMPARED)
    .map((f) => f.id)

  function set(key: 'etape' | 'choix', value: string | null) {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value)
    else next.delete(key)
    startTransition(() => {
      show(next)
      setAddress(next, { replace: true })
    })
  }
  const choose = (ids: string[]) => set('choix', ids.join(','))

  function blocked(card: ListingCard): string | null {
    if (chosen.length === 0 || chosen.includes(card.id)) return null
    if (card.kind !== kind)
      return kind === 'for_rent' ? 'pas avec des locations' : 'pas avec des ventes'
    return chosen.length >= MAX_COMPARED ? `${MAX_COMPARED} biens au plus` : null
  }

  return (
    <div className="workspace-page">
      <h1 className="text-2xl font-semibold tracking-tight">Favoris</h1>
      <p className="text-sm text-muted">
        Votre projet : étapes, notes, visites et offres. Cochez deux à quatre biens pour les
        comparer.
      </p>
      {query.isPending ? (
        <SkeletonGroup label="Chargement des favoris…" className={GRID}>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex gap-3 rounded-xl border border-line bg-panel p-3">
              <Skeleton className="aspect-[4/3] w-32 shrink-0" />
              <div className="flex-1 space-y-2">
                <Skeleton className="h-5 w-1/3" />
                <Skeleton className="h-4 w-2/3" />
                <Skeleton className="h-4 w-1/2" />
              </div>
            </div>
          ))}
        </SkeletonGroup>
      ) : query.isError ? (
        <p role="alert" className="mt-5 text-sm">
          Les favoris ne se chargent pas.
        </p>
      ) : favorites.length === 0 ? (
        <p className="mt-5 text-sm text-muted">
          Aucun favori. Touchez le cœur d’une{' '}
          <Link to="/annonces" className="text-accent-fg underline underline-offset-2">
            annonce
          </Link>{' '}
          pour la retrouver ici.
        </p>
      ) : (
        <>
          <div role="group" aria-label="Étape" className="mt-5 flex flex-wrap gap-1.5 text-sm">
            <StageButton
              label="Tous"
              count={favorites.length}
              on={!stage}
              onClick={() => set('etape', null)}
            />
            {STAGES.map(([key, label]) => (
              <StageButton
                key={key}
                label={label}
                count={favorites.filter((f) => f.stage === key).length}
                on={stage === key}
                onClick={() => set('etape', key)}
              />
            ))}
          </div>
          <p role="status" className="sr-only">
            {formatCount(shown.length, 'bien affiché', 'biens affichés')}
          </p>
          {found.isError && (
            <p role="alert" className="mt-4 text-sm text-accent-fg">
              Les annonces ne se chargent pas : voici ce qui était affiché à l’ajout.
            </p>
          )}
          {shown.length === 0 && (
            <p className="mt-5 text-sm text-muted">Aucun bien à cette étape.</p>
          )}
          <div className={GRID}>
            {STAGES.flatMap(([key, label]) => {
              const here = shown.filter((f) => f.stage === key)
              if (here.length === 0) return []
              return [
                <h2 key={key} className="col-span-full mt-2 text-lg font-semibold tracking-tight">
                  {label} <span className="font-normal text-muted">{here.length}</span>
                </h2>,
                ...here.map((f) => {
                  const card = cardFor(f)
                  return (
                    <FavoriteCard
                      key={f.id}
                      favorite={f}
                      card={card}
                      known={
                        cards.has(f.id)
                          ? 'listed'
                          : found.isSuccess && !found.isPlaceholderData
                            ? 'missing'
                            : 'loading'
                      }
                      compared={chosen.includes(f.id)}
                      blocked={blocked(card)}
                      onCompare={
                        comparable(card.kind)
                          ? (on) =>
                              choose(on ? [...chosen, f.id] : chosen.filter((id) => id !== f.id))
                          : undefined
                      }
                    />
                  )
                }),
              ]
            })}
          </div>
          {chosen.length > 0 && <CompareBar ids={chosen} kind={kind} onClear={() => choose([])} />}
        </>
      )}
    </div>
  )
}

function StageButton({
  label,
  count,
  on,
  onClick,
}: {
  label: string
  count: number
  on: boolean
  onClick: () => void
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className="min-h-9 rounded-full border border-line px-3 py-1 hover:bg-panel-hover aria-pressed:border-accent aria-pressed:bg-panel-hover aria-pressed:font-medium"
    >
      {label} <span className="text-muted">{count}</span>
    </button>
  )
}

/** The ads chosen, always in reach at the bottom of the page. */
function CompareBar({
  ids,
  kind,
  onClear,
}: {
  ids: string[]
  kind: ListingCard['kind']
  onClear: () => void
}) {
  const enough = ids.length >= MIN_COMPARED
  return (
    <section
      aria-label="Comparaison"
      className="sticky bottom-3 z-20 mt-5 flex flex-wrap items-center gap-x-4 gap-y-2 rounded-xl border border-line bg-panel p-3 text-sm shadow-xl"
    >
      <p role="status" className="grow">
        <span className="font-medium">
          {formatCount(ids.length, 'bien choisi', 'biens choisis')}
        </span>{' '}
        <span className="text-muted">
          {enough
            ? `· ${kind === 'for_rent' ? 'locations' : 'ventes'} seulement, ${MAX_COMPARED} au plus`
            : '· cochez-en un autre'}
        </span>
      </p>
      <button
        type="button"
        onClick={onClear}
        className="ml-auto px-2 py-2 text-muted hover:text-fg"
      >
        Tout décocher
      </button>
      {enough && (
        <Link
          to={compareUrl(ids)}
          className="rounded-md bg-accent-strong px-3 py-2 font-medium text-white hover:bg-accent-hover"
        >
          Comparer
        </Link>
      )}
    </section>
  )
}
