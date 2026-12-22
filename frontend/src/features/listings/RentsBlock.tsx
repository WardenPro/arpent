import { Link } from 'react-router'
import type { ListingFull, RentMarket } from '../../api/client'
import { formatCount, formatDate, formatDistance, formatPrice } from '../../lib/format'
import { MarketTable } from './MarketTable'
import { useListingOrigin } from './opener'

type Summary = NonNullable<RentMarket['summaries']>[number]
type Nearby = NonNullable<RentMarket['nearby']>[number]

const rent = (v: number) => formatPrice(v, 'for_rent')

function scopeLabel(s: Summary): string {
  if (s.scope === 'nearby') return `À moins de ${formatDistance(s.radius_m!)}`
  return s.scope === 'department' ? `Département ${s.name}` : s.name!
}

/** « 6 % sous le loyer médian », « au niveau du loyer médian »: the ad against a median. */
function versus(own: number, median: number): string {
  const pct = Math.round((own / median - 1) * 100)
  if (pct === 0) return 'au niveau du loyer médian'
  // Stryker disable next-line EqualityOperator: a gap of 0 has already returned
  return `${Math.abs(pct)} % ${pct < 0 ? 'sous le' : 'au-dessus du'} loyer médian`
}

/**
 * « Loyers aux alentours » — what comparable homes let for, per month: around
 * the ad, in its commune and in its department, then the nearest ones one by
 * one. No sale and no price per m² here: those are the other view (`RentalMarket`).
 */
export function RentsBlock({
  listing,
  rents,
}: {
  listing: ListingFull
  rents: RentMarket | null | undefined
}) {
  // Stryker disable next-line ArrayDeclaration: a stand-in entry has no ad and no median, and shows nothing
  const summaries = rents?.summaries ?? []
  const nearby = rents?.nearby ?? []
  const reference = rents?.reference
  const band = rents?.surface_band
  // The closest scale with enough ads for a median is the one to judge by.
  const local = summaries.find((s) => s.median != null)
  const found = summaries.some((s) => s.n > 0)
  return (
    <section aria-labelledby="rents-title" className="flex flex-col gap-4">
      <h2 id="rents-title" className="text-lg font-semibold">
        Loyers aux alentours
      </h2>
      {local && listing.price != null && (
        <p className="text-sm text-muted">
          Ce bien est{' '}
          <span className="font-medium text-fg">{versus(listing.price, local.median!)}</span> (
          {scopeLabel(local)}, {rent(local.median!)}).
        </p>
      )}
      {found ? (
        <MarketTable
          caption={`Loyers de biens comparables${band ? `, de ${band[0]} à ${band[1]} m²` : ''}`}
          head={['Secteur', 'Loyer médian', 'La moitié des loyers', 'Annonces']}
          right={[1, 2, 3]}
        >
          {summaries.map((s) => (
            <tr key={s.scope}>
              <td>{scopeLabel(s)}</td>
              <td className="text-right font-medium tabular-nums">
                {s.median != null ? rent(s.median) : 'trop peu d’annonces'}
              </td>
              <td className="text-right text-muted tabular-nums">
                {s.p25 != null && s.p75 != null
                  ? `${formatPrice(s.p25)} – ${formatPrice(s.p75)}`
                  : '—'}
              </td>
              <td className="text-right tabular-nums">{s.n}</td>
            </tr>
          ))}
        </MarketTable>
      ) : (
        <p className="text-sm text-muted">
          Aucune location comparable dans nos annonces, ni autour ni dans le département.
        </p>
      )}
      {nearby.length > 0 && <Rentals rentals={nearby} />}
      {reference && (
        <p className="text-sm text-muted">
          Loyer estimé pour cette surface à {reference.commune} :{' '}
          <span className="font-medium text-fg">{rent(reference.rent)}</span>
          {reference.low != null && reference.high != null && (
            <>
              , entre {formatPrice(reference.low)} et {formatPrice(reference.high)}
            </>
          )}
          , charges comprises, non meublé (Carte des loyers {reference.year}, ANIL).
        </p>
      )}
      {found && (
        <p className="text-xs text-muted">
          Loyers demandés dans les annonces, en ligne ou retirées depuis moins d’un an. Charges et
          meublé : selon l’annonce. Positions souvent approximatives.
        </p>
      )}
    </section>
  )
}

function Rentals({ rentals }: { rentals: Nearby[] }) {
  const origin = useListingOrigin()
  return (
    <MarketTable
      caption="Locations comparables à proximité"
      head={['Bien', 'Distance', 'Surface', 'Loyer', 'Annonce']}
      right={[1, 2, 3]}
    >
      {rentals.map((r) => (
        <tr key={r.id}>
          <td>
            <Link
              to={`/annonces/${encodeURIComponent(r.id)}`}
              state={origin}
              className="underline underline-offset-2 hover:text-accent-fg"
            >
              {[r.rooms ? formatCount(r.rooms, 'pièce', 'pièces') : 'Location', r.city]
                .filter(Boolean)
                .join(', ')}
            </Link>
          </td>
          <td className="text-right text-muted tabular-nums">{formatDistance(r.dist_m)}</td>
          <td className="text-right tabular-nums">
            {r.surface ? `${Math.round(r.surface)} m²` : '—'}
          </td>
          <td className="text-right font-medium tabular-nums">{rent(r.price)}</td>
          <td className="text-muted">
            {r.removed_at ? `retirée le ${formatDate(r.removed_at)}` : 'en ligne'}
          </td>
        </tr>
      ))}
    </MarketTable>
  )
}
