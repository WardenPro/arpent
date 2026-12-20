import type { Environs, NearbyCategory, RiskLine } from '../../api/client'
import { useEnvirons } from '../../api/listings'
import { Skeleton, SkeletonGroup } from '../../components/Skeleton'
import { formatDistance } from '../../lib/format'

const n = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

const STATUS: Record<RiskLine['status'], { label: string; className: string }> = {
  high: { label: 'À regarder', className: 'border border-accent/40 text-accent-fg' },
  low: { label: 'Faible', className: 'bg-panel-hover text-fg/80' },
  none: { label: 'Rien de recensé', className: 'bg-success/15 text-success-fg' },
  unknown: { label: 'Non renseigné', className: 'bg-panel-hover text-muted' },
  error: { label: 'Indisponible', className: 'bg-panel-hover text-muted' },
}

const SCOPE: Record<RiskLine['scope'], string> = {
  commune: 'donnée communale',
  point: 'autour de la position approximative',
}

/**
 * « Risques », « Transports », « Écoles », « Santé et commerces » — what is
 * around the ad. Loaded apart from the ad itself: while it comes, its own
 * skeleton; if it fails, one quiet line, and the rest of the page stands.
 */
export function EnvironsBlocks({ listingId }: { listingId: string }) {
  const query = useEnvirons(listingId)
  if (query.isPending) return <EnvironsSkeleton />
  if (query.isError) {
    return (
      <section aria-labelledby="environs-error" className="text-sm text-muted">
        <h2 id="environs-error" className="mb-1 text-lg font-semibold text-fg">
          Environs
        </h2>
        <p>Risques et lieux à proximité indisponibles pour le moment.</p>
      </section>
    )
  }
  const data = query.data
  const places = data.sources.find((s) => s.name === 'places')
  return (
    // Side by side once the page is wide enough for two readable columns.
    <div className="grid grid-cols-1 items-start gap-6 @6xl:grid-cols-2">
      <RisksBlock risks={data.risks} />
      <PlacesBlock
        id="transports"
        title="Transports à proximité"
        categories={data.transports}
        source={places}
      />
      <PlacesBlock
        id="ecoles"
        title="Écoles à proximité"
        categories={data.schools}
        source={places}
      />
      <PlacesBlock
        id="services"
        title="Santé et commerces"
        categories={[...data.health, ...data.shops]}
        source={places}
      />
      {data.notes.length > 0 && (
        <ul
          className="flex flex-col gap-1 text-xs text-muted @6xl:col-span-2"
          aria-label="À savoir"
        >
          {data.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
    </div>
  )
}

function EnvironsSkeleton() {
  return (
    <SkeletonGroup label="Chargement des environs" className="flex flex-col gap-6">
      {Array.from({ length: 3 }, (_, block) => (
        <div key={block} className="flex flex-col gap-2">
          <Skeleton className="h-5 w-48" />
          <div className="grid grid-cols-1 gap-3 rounded-xl border border-line bg-panel p-4 sm:grid-cols-2">
            {Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="flex justify-between gap-4">
                <Skeleton className="h-4 w-32" />
                <Skeleton className="h-4 w-16" />
              </div>
            ))}
          </div>
        </div>
      ))}
    </SkeletonGroup>
  )
}

export function RisksBlock({ risks }: { risks: Environs['risks'] }) {
  return (
    <section aria-labelledby="risques">
      <h2 id="risques" className="mb-2 text-lg font-semibold">
        Risques (Géorisques)
      </h2>
      {risks.length === 0 ? (
        <p className="text-sm text-muted">
          Ni position ni commune connues pour cette annonce : aucun risque à consulter.
        </p>
      ) : (
        <ul className="divide-y divide-line rounded-xl border border-line bg-panel text-sm">
          {risks.map((risk) => (
            <RiskItem key={risk.kind} risk={risk} />
          ))}
        </ul>
      )}
    </section>
  )
}

function RiskItem({ risk }: { risk: RiskLine }) {
  const status = STATUS[risk.status]
  const details = risk.details
  return (
    <li className="flex flex-col gap-1 p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="font-medium">
          {risk.label} <span className="text-xs font-normal text-muted">({SCOPE[risk.scope]})</span>
        </span>
        <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${status.className}`}>
          {status.label}
        </span>
      </div>
      {risk.level && <p className="text-fg/85">{risk.level}</p>}
      {risk.status === 'error' && (
        <p className="text-xs text-muted">Géorisques n’a pas répondu pour cette famille.</p>
      )}
      {details.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-muted">
          {details.map((d) => (
            <li key={d}>{d}</li>
          ))}
        </ul>
      )}
    </li>
  )
}

export function PlacesBlock({
  id,
  title,
  categories,
  source,
}: {
  id: string
  title: string
  categories: NearbyCategory[]
  source?: Environs['sources'][number]
}) {
  let empty: string | null = null
  if (categories.length === 0) {
    empty =
      source?.error === 'annonce sans coordonnées'
        ? 'Position inconnue : pas de lieux à proximité à chercher.'
        : 'Lieux à proximité indisponibles pour le moment ; réessayez plus tard.'
  }
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className="mb-2 text-lg font-semibold">
        {title}
      </h2>
      {empty ? (
        <p className="text-sm text-muted">{empty}</p>
      ) : (
        <ul className="grid grid-cols-1 gap-x-8 gap-y-3 rounded-xl border border-line bg-panel p-4 text-sm sm:grid-cols-2">
          {categories.map((c) => (
            <PlaceCategory key={c.key} category={c} />
          ))}
        </ul>
      )}
    </section>
  )
}

function PlaceCategory({ category }: { category: NearbyCategory }) {
  const nearest = category.nearest
  const within = `à moins de ${formatDistance(category.radius_m)}`
  return (
    <li className="flex flex-col gap-1">
      <div className="flex justify-between gap-4">
        <span className="font-medium">{category.label}</span>
        <span className="text-right text-muted">
          {category.count > 0 ? `${n.format(category.count)} ${within}` : `Rien ${within}`}
        </span>
      </div>
      {nearest.length > 0 && (
        <ul aria-label={`${category.label} les plus proches`} className="flex flex-col text-xs">
          {nearest.map((p, i) => (
            <li key={`${p.name ?? ''}-${i}`} className="flex justify-between gap-4">
              <span className="truncate text-fg/85">{p.name ?? 'Sans nom'}</span>
              <span className="shrink-0 text-muted">{formatDistance(p.distance_m)}</span>
            </li>
          ))}
        </ul>
      )}
    </li>
  )
}
