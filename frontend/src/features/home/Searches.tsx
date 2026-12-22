import { BellRing } from 'lucide-react'
import { type ReactNode, useState } from 'react'
import { Link } from 'react-router'
import { useSearches } from '../../api/account'
import type { SavedSearch } from '../../api/client'
import { useListingsPreview } from '../../api/listings'
import { formatCount } from '../../lib/format'
import { listingsUrl } from '../../lib/nav'
import {
  chipsFromFilters,
  DEFAULT_KIND,
  filtersFromParams,
  type Kind,
} from '../../lib/searchParams'
import { useNarrowScreen } from '../../lib/useNarrowScreen'
import { Ads, AdsSkeleton } from './Ads'
import { Pager } from './Pager'
import { Notice, Section } from './Section'
import { usePages } from './usePages'

const TITLE = 'Vos recherches'
const ID = 'home-searches'
const SHOWN = 3
const KINDS: Record<Kind, string> = { for_sale: 'Vente', for_rent: 'Location', car: 'Voiture' }

/**
 * Nothing found yet, or no search saved: what to do about it, above the latest
 * ads of the same kind, so the block is never left blank.
 */
function Latest({ kind, children }: { kind: Kind; children: ReactNode }) {
  const phone = useNarrowScreen()
  const found = useListingsPreview({ kind })
  if (found.isPending)
    return <AdsSkeleton label="Chargement des dernières annonces…" room={SHOWN} />
  const ads = found.data?.listings ?? []
  if (ads.length === 0) return <Notice>{children}</Notice>
  return (
    <>
      <p className="mb-3 text-sm text-muted">{children} En attendant, les dernières annonces :</p>
      <Ads cards={phone ? ads : ads.slice(0, SHOWN)} room={SHOWN} />
    </>
  )
}

/** The saved searches, one button each: the one picked runs, the others wait. */
function Tabs({
  searches,
  picked,
  onPick,
}: {
  searches: SavedSearch[]
  picked: string
  onPick: (id: string) => void
}) {
  return (
    <div
      role="group"
      aria-label="Choisir une recherche"
      className="flex min-w-0 flex-1 gap-2 overflow-x-auto p-0.5"
    >
      {searches.map((s) => (
        <button
          key={s.id}
          type="button"
          aria-pressed={s.id === picked}
          onClick={() => onPick(s.id)}
          className="flex h-9 max-w-80 shrink-0 items-center gap-2 rounded-full border border-line px-4 text-sm hover:bg-panel-hover aria-pressed:border-accent aria-pressed:bg-accent aria-pressed:text-black"
        >
          <span className="truncate">{s.name}</span>
          {(s.alert_new || s.alert_price_drop) && (
            <span role="img" aria-label="Alertes actives" title="Alertes actives">
              <BellRing size={13} />
            </span>
          )}
        </button>
      ))}
    </div>
  )
}

/** The picked search: its criteria, how many ads it finds and the first of them. */
function Results({
  searches,
  search,
  onPick,
}: {
  searches: SavedSearch[]
  search: SavedSearch
  onPick: (id: string) => void
}) {
  const filters = filtersFromParams(new URLSearchParams(search.query))
  const kind = filters.kind ?? DEFAULT_KIND
  const found = useListingsPreview(filters)
  const phone = useNarrowScreen()
  // Stryker disable next-line ArrayDeclaration: nothing reads the ads before they are loaded
  const ads = found.data?.listings ?? []
  const pages = usePages(ads, phone ? ads.length : SHOWN)
  const criteria = [KINDS[kind], ...chipsFromFilters(filters).map((c) => c.label)]
  return (
    <Section
      id={ID}
      title={TITLE}
      steer={
        <>
          <Tabs searches={searches} picked={search.id} onPick={onPick} />
          <Pager what={TITLE} {...pages} />
        </>
      }
    >
      <div className="mb-3 flex items-baseline justify-between gap-4 text-sm">
        <p className="min-w-0 truncate text-muted">{criteria.join(' · ')}</p>
        <Link
          to={listingsUrl(search.query)}
          className="shrink-0 text-accent-fg underline-offset-2 hover:underline"
        >
          {found.data?.total === 0
            ? 'Modifier la recherche'
            : found.data
              ? `Voir ${formatCount(found.data.total, 'annonce', 'annonces')}`
              : 'Ouvrir la recherche'}
        </Link>
      </div>
      {found.isPending ? (
        <AdsSkeleton label={`Chargement des annonces de ${search.name}…`} room={SHOWN} />
      ) : found.isError ? (
        <Notice>Annonces indisponibles.</Notice>
      ) : pages.shown.length === 0 ? (
        <Latest kind={kind}>Aucune annonce pour ces critères.</Latest>
      ) : (
        <Ads cards={pages.shown} room={SHOWN} />
      )}
    </Section>
  )
}

/** « Vos recherches » : one at a time, with the photos of what it finds: turned three by three, swiped on a phone. */
export function Searches() {
  const query = useSearches()
  // Stryker disable next-line StringLiteral: no search has either for id
  const [picked, setPicked] = useState('')
  const searches = query.data ?? []
  const search = searches.find((s) => s.id === picked) ?? searches[0]
  // Keyed, so another search starts on its first page.
  if (search)
    return <Results key={search.id} searches={searches} search={search} onPick={setPicked} />
  return (
    <Section id={ID} title={TITLE}>
      {query.isPending ? (
        <AdsSkeleton label="Chargement des recherches…" room={SHOWN} />
      ) : query.isError ? (
        <Notice>Recherches indisponibles.</Notice>
      ) : (
        <Latest kind={DEFAULT_KIND}>
          Sauvegardez une recherche depuis{' '}
          <Link to="/annonces" className="text-accent-fg underline">
            les annonces
          </Link>{' '}
          : ses biens s’afficheront ici.
        </Latest>
      )}
    </Section>
  )
}
