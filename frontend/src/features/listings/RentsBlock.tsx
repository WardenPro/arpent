import { Fragment } from 'react'
import { Link } from 'react-router'
import type { ListingFull, RentMarket } from '../../api/client'
import { formatCount, formatDate, formatDistance, formatPrice } from '../../lib/format'
import { furnishedLabel, noDearer, type Furnished } from '../../lib/furnished'
import { Inversion } from '../map/FurnishingSplit'
import { FurnishedTag } from './FurnishedTag'
import { MarketTable } from './MarketTable'
import { useListingOrigin } from './opener'

type Summary = NonNullable<RentMarket['summaries']>[number]
type Nearby = NonNullable<RentMarket['nearby']>[number]
type Reference = NonNullable<RentMarket['reference']>

const rent = (v: number) => formatPrice(v, 'for_rent')
const PREMIUM = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 1 })

/** The two sides of a scale, in the order they are shown. */
const SIDES = [
  [true, 'furnished'],
  [false, 'unfurnished'],
] as const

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

/** What the ad is judged by, at one scale: its own side when it has a median, else every rental. */
function yardstick(s: Summary, furnished: Furnished): { median: number; among: string } {
  const side = SIDES.find(([state]) => state === furnished)
  const same = side && s.by_furnishing[side[1]].median
  if (same != null) {
    return { median: same, among: ` des locations ${furnished ? 'meublées' : 'non meublées'}` }
  }
  return { median: s.median!, among: side ? ', meublé et non meublé confondus' : '' }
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
  const judge = local && yardstick(local, rents!.furnished)
  return (
    <section aria-labelledby="rents-title" className="flex flex-col gap-4">
      <h2 id="rents-title" className="text-lg font-semibold">
        Loyers aux alentours
      </h2>
      {judge && listing.price != null && (
        <p className="text-sm text-muted">
          Ce bien est{' '}
          <span className="font-medium text-fg">{versus(listing.price, judge.median)}</span>
          {judge.among} ({scopeLabel(local)}, {rent(judge.median)}).
        </p>
      )}
      {found ? (
        <MarketTable
          caption={`Loyers de biens comparables${band ? `, de ${band[0]} à ${band[1]} m²` : ''}`}
          head={['Secteur', 'Loyer médian', 'La moitié des loyers', 'Annonces']}
          right={[1, 2, 3]}
        >
          {summaries.map((s) => (
            <Fragment key={s.scope}>
              <tr>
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
              <Sides summary={s} />
            </Fragment>
          ))}
        </MarketTable>
      ) : (
        <p className="text-sm text-muted">
          Aucune location comparable dans nos annonces, ni autour ni dans le département.
        </p>
      )}
      {summaries.some(({ by_furnishing: { furnished, unfurnished } }) =>
        noDearer(furnished.median, unfurnished.median),
      ) && <Inversion />}
      {nearby.length > 0 && <Rentals rentals={nearby} />}
      {reference && <Estimate reference={reference} />}
      {found && (
        <p className="text-xs text-muted">
          Loyers demandés dans les annonces, en ligne ou retirées depuis moins d’un an. Charges :
          selon l’annonce. Une annonce qui ne dit pas si elle est meublée ne compte que dans
          l’ensemble. Positions souvent approximatives.
        </p>
      )}
    </section>
  )
}

/** Under a scale, its furnished and its unfurnished rentals; nothing when no ad says which it is. */
function Sides({ summary }: { summary: Summary }) {
  const split = summary.by_furnishing
  if (split.furnished.n + split.unfurnished.n === 0) return null
  return SIDES.map(([state, key]) => {
    const { n, median } = split[key]
    return (
      <tr key={key} className="border-t-0! text-muted">
        <td>
          <span className="pl-3">{furnishedLabel(state)}</span>
          {/* On a phone the last column is out of sight. */}
          <span className="sm:hidden"> ({n})</span>
        </td>
        <td className="text-right tabular-nums">
          {median != null ? rent(median) : 'trop peu d’annonces'}
        </td>
        <td />
        <td className="text-right tabular-nums">{n}</td>
      </tr>
    )
  })
}

/** The « Carte des loyers » rent of this home: a furnished one is the unfurnished, plus the premium. */
function Estimate({ reference }: { reference: Reference }) {
  const { low, high, premium_pct: premium } = reference
  return (
    <p className="text-sm text-muted">
      Loyer estimé pour cette surface à {reference.commune} :{' '}
      <span className="font-medium text-fg">{rent(reference.rent)}</span>
      {low != null && high != null && (
        <>
          , entre {formatPrice(low)} et {formatPrice(high)}
        </>
      )}
      , charges comprises, {reference.furnished ? 'meublé' : 'non meublé'}
      {reference.furnished &&
        premium != null &&
        `, dont une prime du meublé de ${PREMIUM.format(premium)} %`}{' '}
      (Carte des loyers {reference.year}, ANIL).
    </p>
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
            {/* On a phone the tag goes under the name: the table keeps its width. */}
            <span className="flex flex-col items-start gap-1 sm:flex-row sm:items-center sm:gap-2">
              <Link
                to={`/annonces/${encodeURIComponent(r.id)}`}
                state={origin}
                className="underline underline-offset-2 hover:text-accent-fg"
              >
                {[r.rooms ? formatCount(r.rooms, 'pièce', 'pièces') : 'Location', r.city]
                  .filter(Boolean)
                  .join(', ')}
              </Link>
              <FurnishedTag furnished={r.furnished} />
            </span>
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
