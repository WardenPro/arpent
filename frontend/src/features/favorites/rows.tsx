import type { ReactNode } from 'react'
import type {
  Environs,
  Favorite,
  ListingBudget,
  ListingCard,
  ListingDetail,
  NearbyCategory,
} from '../../api/client'
import { comparable } from '../../lib/comparison'
import {
  formatChange,
  formatCount,
  formatDate,
  formatDistance,
  formatPpsqm,
  formatPrice,
  marketGap,
  onlineFor,
} from '../../lib/format'
import { formatVisit } from '../../lib/tracking'
import { DpeBadge } from '../listings/DpeBadge'
import { moves, priceLevels } from '../listings/priceMoves'

/** What one source says of an ad: its answer, or why there is none. */
export interface Source<T> {
  data?: T
  loading: boolean
  failed: boolean
}

/** One ad of the comparison, and everything known of it. */
export interface Column {
  /** What the reader wrote on it, when it is one of their favourites. */
  favorite?: Favorite
  /** The ad as the site has it, or as it was kept. */
  card: ListingCard
  detail: Source<ListingDetail>
  budget: Source<ListingBudget>
  environs: Source<Environs>
}

/** A line of the comparison. */
export interface Row {
  label: string
  /** What it rests on, under the label. */
  basis?: string
  /** The source whose answer it waits for. */
  source?: 'detail' | 'budget' | 'environs'
  /** Null: this ad does not say. */
  cell: (c: Column) => ReactNode
  /** What the cell says instead of « Non renseigné ». */
  missing?: string
  /**
   * On a line where one end is better for anyone: which, the figure as shown,
   * and its mark. The mark states a fact and gives no advice: the ad furthest
   * under the market is the lowest, and that usually has a reason.
   */
  best?: { is: 'low' | 'high'; word: string; value: (c: Column) => number | null }
}

const n = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const eur = (v: number) => `${n.format(v)} €`

/** Two figures shown the same are the same: what the eye cannot tell apart is not ranked. */
const shown = (v: number | null | undefined) => (v == null ? null : Math.round(v))
/** A rent per m² is shown to the cent. */
const shownCents = (v: number | null | undefined) => (v == null ? null : Math.round(v * 100))
/** Under a kilometre a distance is shown to the metre, beyond to the hundred. */
const shownDistance = (m: number | null | undefined) => {
  if (m == null) return null
  // Stryker disable next-line EqualityOperator: 1 000 m reads 1 000 rounded either way
  return m >= 1000 ? Math.round(m / 100) * 100 : Math.round(m)
}

/** A plot is priced on its land, a parking space as a whole: neither compares with a home. */
const NOT_BY_LIVING_AREA: ListingCard['property_type'][] = ['land', 'parking']

/** A price that says nothing beside another: a life annuity, a share. */
const plain = (c: Column) => !c.card.price_warning

/** The nearest place of these kinds, and how far they were looked for. */
function nearest(categories: NearbyCategory[] | undefined, keys: string[]) {
  // Stryker disable next-line ArrayDeclaration: a stand-in entry has no key, so the filter drops it
  const looked = (categories ?? []).filter((c) => keys.includes(c.key))
  if (looked.length === 0) return null
  const found = looked.flatMap((c) => c.nearest)
  return {
    metres: found.length ? Math.min(...found.map((p) => p.distance_m)) : null,
    radius: Math.max(...looked.map((c) => c.radius_m)),
  }
}

/** To a station or a school: the distance stored with the ad (up to 25 km), else the places around it. */
function distance(
  c: Column,
  stored: 'station_m' | 'ecole_m',
  group: 'transports' | 'schools',
  keys: string[],
): { metres: number | null; radius?: number } | null {
  const metres = c.card.proximity?.[stored]
  if (metres != null) return { metres }
  return nearest(c.environs.data?.[group], keys)
}

const station = (c: Column) => distance(c, 'station_m', 'transports', ['rail_station'])
const school = (c: Column) =>
  distance(c, 'ecole_m', 'schools', ['nursery_school', 'primary_school'])

function distanceCell(to: ReturnType<typeof distance>): ReactNode {
  if (!to) return null
  if (to.metres != null) return formatDistance(to.metres)
  return <span className="text-muted">Aucune à moins de {formatDistance(to.radius!)}</span>
}

/** The rents asked around: the closest scale with enough ads for a median. */
function rentGap(c: Column): number | null {
  const local = c.detail.data?.rents?.summaries.find((s) => s.median != null)
  if (local?.median == null || c.card.price == null) return null
  return (1 - c.card.price / local.median) * 100
}

function priceMoves(detail?: ListingDetail): ReactNode {
  // Stryker disable next-line ArrayDeclaration: a stand-in entry has no price, and priceLevels drops it
  const levels = priceLevels(detail?.price_history ?? [])
  const first = levels[0]
  if (!first) return null
  if (levels.length === 1) return `Inchangé depuis le ${formatDate(first.observed_at)}`
  const last = levels[levels.length - 1]!
  return (
    <>
      {formatChange(first.price, last.price)}
      {small(`${moves(levels)} depuis le ${formatDate(first.observed_at)}`)}
    </>
  )
}

/** A second line under a figure. */
const small = (children: ReactNode) => (
  <span className="block text-xs font-normal text-muted">{children}</span>
)

function risksCell(environs?: Environs): ReactNode {
  const risks = environs?.risks ?? []
  if (risks.length === 0) return null
  const high = risks.filter((r) => r.status === 'high')
  const silent = risks.filter((r) => r.status === 'unknown' || r.status === 'error').length
  return (
    <>
      {high.length > 0 ? (
        <ul className="flex flex-col gap-1.5">
          {high.map((r) => (
            <li key={r.kind}>
              {r.label}
              {r.level && small(r.level)}
            </li>
          ))}
        </ul>
      ) : (
        silent < risks.length && 'Aucun à regarder de près'
      )}
      {silent > 0 && small(formatCount(silent, 'risque non renseigné', 'risques non renseignés'))}
    </>
  )
}

const DPE = 'GFEDCBA'
const dpe = (c: Column) => {
  const rank = DPE.indexOf(c.card.dpe?.toUpperCase() || '?')
  return rank < 0 ? null : rank
}

const SALE: Row[] = [
  {
    label: 'Prix',
    cell: ({ card }) =>
      card.price == null ? null : (
        <>
          <span className="text-base font-semibold">{formatPrice(card.price, card.kind)}</span>
          {card.price_warning && small(`${card.price_warning} · non comparable`)}
        </>
      ),
    best: { is: 'low', word: 'Le plus bas', value: (c) => (plain(c) ? shown(c.card.price) : null) },
  },
  {
    label: 'Prix au m²',
    source: 'detail',
    cell: ({ card }) => formatPpsqm(card.price_per_sqm),
    best: {
      is: 'low',
      word: 'Le plus bas',
      value: ({ card }) =>
        NOT_BY_LIVING_AREA.includes(card.property_type) ? null : shown(card.price_per_sqm),
    },
  },
  {
    label: 'Écart au marché',
    basis: 'ventes DVF autour',
    source: 'detail',
    cell: ({ card }) => marketGap(card.market?.decote_pct),
    missing: 'Non calculé',
    best: { is: 'high', word: 'Le plus bas', value: ({ card }) => shown(card.market?.decote_pct) },
  },
  {
    label: 'Mensualité',
    basis: 'crédit et assurance',
    source: 'budget',
    cell: ({ budget }) => {
      const loan = budget.data?.purchase
      return loan ? `${eur(loan.monthly_payment)}/mois` : null
    },
    missing: 'Non calculée',
    best: {
      is: 'low',
      word: 'La plus basse',
      value: ({ budget }) => shown(budget.data?.purchase?.monthly_payment),
    },
  },
]

const RENT: Row[] = [
  {
    label: 'Loyer',
    cell: ({ card }) =>
      card.price == null ? null : (
        <span className="text-base font-semibold">{formatPrice(card.price, card.kind)}</span>
      ),
    best: { is: 'low', word: 'Le plus bas', value: ({ card }) => shown(card.price) },
  },
  {
    label: 'Loyer au m²',
    source: 'detail',
    cell: ({ card }) => formatPpsqm(card.price_per_sqm, 'for_rent'),
    best: { is: 'low', word: 'Le plus bas', value: ({ card }) => shownCents(card.price_per_sqm) },
  },
  {
    label: 'Écart au marché',
    basis: 'loyers demandés autour',
    source: 'detail',
    cell: (c) => marketGap(rentGap(c)),
    missing: 'Trop peu d’annonces',
    best: { is: 'high', word: 'Le plus bas', value: (c) => shown(rentGap(c)) },
  },
  {
    label: 'Revenu net nécessaire',
    source: 'budget',
    cell: ({ budget }) => {
      const rent = budget.data?.rent
      return rent ? `${eur(rent.income_required)}/mois` : null
    },
    missing: 'Non calculé',
    best: {
      is: 'low',
      word: 'Le plus bas',
      value: ({ budget }) => shown(budget.data?.rent?.income_required),
    },
  },
]

const PRICE_MOVES: Row = {
  label: 'Évolution du prix',
  source: 'detail',
  cell: ({ detail }) => priceMoves(detail.data),
}

// Neither a surface nor a time on the market is better in itself: no best there.
const COMMON: Row[] = [
  {
    label: 'Surface',
    source: 'detail',
    cell: ({ card }) => (card.surface ? `${n.format(card.surface)} m²` : null),
  },
  {
    label: 'Pièces',
    source: 'detail',
    cell: ({ card }) => card.rooms ?? null,
  },
  {
    label: 'DPE',
    source: 'detail',
    cell: ({ card }) => (card.dpe ? <DpeBadge value={card.dpe} /> : null),
    best: { is: 'high', word: 'Le meilleur', value: dpe },
  },
  {
    label: 'En ligne',
    source: 'detail',
    cell: ({ card, detail }) => {
      const days = onlineFor(detail.data?.listing.days_online)
      if (!days) return null
      return (
        <>
          {days}
          {card.removed_at ? small(`retirée le ${formatDate(card.removed_at)}`) : null}
        </>
      )
    },
  },
  PRICE_MOVES,
  {
    label: 'Gare',
    basis: 'à vol d’oiseau',
    source: 'environs',
    cell: (c) => distanceCell(station(c)),
    best: { is: 'low', word: 'La plus proche', value: (c) => shownDistance(station(c)?.metres) },
  },
  {
    label: 'École',
    basis: 'maternelle ou élémentaire',
    source: 'environs',
    cell: (c) => distanceCell(school(c)),
    best: { is: 'low', word: 'La plus proche', value: (c) => shownDistance(school(c)?.metres) },
  },
  {
    label: 'Risques à regarder',
    basis: 'Géorisques',
    source: 'environs',
    cell: ({ environs }) => risksCell(environs.data),
  },
]

export const NOT_KEPT = <span className="text-muted">Pas dans vos favoris</span>

/** What was written on a favourite; on another ad, why there is nothing. */
const written = (say: (f: Favorite) => ReactNode) => (c: Column) =>
  c.favorite ? say(c.favorite) : NOT_KEPT

const TRACKING: Row[] = [
  {
    label: 'Visite',
    cell: written((f) => (f.visit_at == null ? null : formatVisit(f.visit_at))),
    missing: 'Pas de date',
  },
  {
    label: 'Votre offre',
    cell: written((f) => (f.offer_amount == null ? null : eur(f.offer_amount))),
    missing: 'Aucune',
  },
  {
    label: 'Votre note',
    cell: written((f) =>
      f.note.trim() ? (
        <span className="block whitespace-pre-line wrap-anywhere">{f.note.trim()}</span>
      ) : null,
    ),
    missing: 'Aucune',
  },
]

/**
 * The lines of a comparison of sales, or of rentals (no offer on a rent);
 * `tracked`: one of the ads at least is a favourite.
 */
export function rowsFor(kind: ListingCard['kind'], tracked: boolean): Row[] {
  if (!comparable(kind)) return []
  const tracking = tracked ? TRACKING : []
  return kind === 'for_rent'
    ? [
        ...RENT,
        ...COMMON.map((r) => (r === PRICE_MOVES ? { ...r, label: 'Évolution du loyer' } : r)),
        ...tracking.filter((r) => r.label !== 'Votre offre'),
      ]
    : [...SALE, ...COMMON, ...tracking]
}
