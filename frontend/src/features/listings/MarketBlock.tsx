import type { ReactNode } from 'react'
import type { ListingDetail, ListingFull } from '../../api/client'
import { confidenceLabel, formatCount, formatPpsqm, formatPrice } from '../../lib/format'
import { NeighbourhoodTrend } from './NeighbourhoodTrend'

const n = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })

// H3 resolutions → a size a reader can picture (mean cell areas).
const SCALES: Record<number, string> = {
  5: 'Grand secteur (~250 km²)',
  6: 'Secteur (~36 km²)',
  7: 'Quartier (~5 km²)',
  8: 'Voisinage (~0,7 km²)',
  9: 'Îlot (~10 ha)',
  10: 'Rue (~1,5 ha)',
}

type Row = Record<string, unknown>
const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)
const str = (v: unknown): string => (typeof v === 'string' ? v : '')

/**
 * « Marché » — the evidence behind « 28 % sous le marché »: the price at every
 * scale around the address, and the sales (or the cars) the ad compares with.
 * The verdict itself sits beside the price (`MarketVerdict`).
 */
export function MarketBlock({ detail }: { detail: ListingDetail }) {
  const cells = (detail.cells ?? []) as Row[]
  const sales = (detail.sales ?? []) as Row[]
  const comparables = Array.isArray(detail.comparables) ? (detail.comparables as Row[]) : []
  const trend = detail.trend
  if (!trend && cells.length === 0 && sales.length === 0 && comparables.length === 0) return null
  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-lg font-semibold">Marché</h2>
      {trend && <NeighbourhoodTrend trend={trend} />}
      {sales.length > 0 && <Sales sales={sales} listing={detail.listing} />}
      {cells.length > 0 && <Scales cells={cells} />}
      {comparables.length > 0 && <Comparables cars={comparables} />}
    </section>
  )
}

/**
 * Why the ad is a deal or not, beside its price: the gap to the local median,
 * the median itself, how many sales it rests on, and where the ad's €/m²
 * falls among them.
 */
export function MarketVerdict({ listing }: { listing: ListingFull }) {
  const position = listing.market
  if (!position) return null
  const reference = (position.market ?? {}) as Row
  const own = listing.kind === 'for_sale' ? num(listing.price_per_sqm) : null
  const strip = [own, reference.median_ppsqm, reference.p25_ppsqm, reference.p75_ppsqm].map(num)
  return (
    <section aria-label="Position sur le marché" className="flex flex-col gap-4">
      <Verdict
        decote={position.decote_pct}
        confidence={position.confidence}
        reference={reference}
      />
      {strip.every((v) => v !== null) && <PricePosition values={strip} />}
    </section>
  )
}

function Verdict({
  decote,
  confidence,
  reference,
}: {
  decote?: number | null
  confidence?: string | null
  reference: Row
}) {
  const median = num(reference.median_ppsqm)
  const expected = num(reference.expected_price)
  const sample = num(reference.n_sales) ?? num(reference.n)
  return (
    <div className="grid grid-cols-2 gap-3 text-sm">
      <Stat label="Écart au marché">
        {decote == null ? (
          '—'
        ) : (
          <span className={decote >= 0 ? 'text-success-fg' : 'text-accent-fg'}>
            {Math.abs(Math.round(decote))} % {decote >= 0 ? 'sous' : 'au-dessus'}
          </span>
        )}
      </Stat>
      <Stat label={median != null ? 'Médiane locale' : 'Prix attendu'}>
        {median != null ? formatPpsqm(median) : expected != null ? formatPrice(expected) : '—'}
      </Stat>
      <Stat label="Fourchette (p25–p75)">
        {num(reference.p25_ppsqm) != null && num(reference.p75_ppsqm) != null
          ? `${n.format(num(reference.p25_ppsqm)!)} – ${n.format(num(reference.p75_ppsqm)!)} €/m²`
          : '—'}
      </Stat>
      <Stat label="Base">
        {sample != null ? `${n.format(sample)} références` : '—'}
        {confidence ? (
          <span className="block text-xs text-muted">confiance {confidenceLabel(confidence)}</span>
        ) : null}
      </Stat>
    </div>
  )
}

/** Where values fall on a strip, in percent, with room left at both ends. */
function scaleOf(values: number[]): (v: number) => number {
  const lo = Math.min(...values)
  const span = Math.max(...values) - lo
  return (v) => (span === 0 ? 50 : 8 + ((v - lo) / span) * 84)
}

/**
 * The ad's €/m² on the local market's strip: the band holds half of the
 * sales (p25 to p75), the tick is their median, the dot is the ad.
 */
function PricePosition({ values }: { values: number[] }) {
  const [own, median, p25, p75] = values as [number, number, number, number]
  const at = scaleOf(values)
  return (
    <div className="text-xs">
      <p className="font-medium">Où se situe ce prix</p>
      <p className="text-muted">
        La bande : la moitié des ventes, de {n.format(p25)} à {n.format(p75)} €/m².
      </p>
      <div
        role="img"
        aria-label={`Ce bien : ${n.format(own)} €/m² ; médiane locale : ${n.format(median)} €/m²`}
        className="relative mt-6 h-10"
      >
        <span className="absolute inset-x-0 top-2 h-2 rounded bg-panel-hover" />
        <span
          className="absolute top-2 h-2 rounded bg-muted/60"
          style={{ left: `${at(p25)}%`, width: `${at(p75) - at(p25)}%` }}
        />
        <span className="absolute top-1 h-4 w-0.5 bg-fg" style={{ left: `${at(median)}%` }} />
        <span
          className="absolute top-1 -ml-2 size-4 rounded-full border-2 border-panel bg-accent"
          style={{ left: `${at(own)}%` }}
        />
        <span
          className="absolute -top-5 -translate-x-1/2 font-medium whitespace-nowrap"
          style={{ left: `clamp(3.5rem, ${at(own)}%, calc(100% - 3.5rem))` }}
        >
          Ce bien {n.format(own)}
        </span>
        <span
          className="absolute top-6 -translate-x-1/2 whitespace-nowrap text-muted"
          style={{ left: `clamp(3.5rem, ${at(median)}%, calc(100% - 3.5rem))` }}
        >
          médiane {n.format(median)}
        </span>
      </div>
    </div>
  )
}

function Stat({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className="text-xs text-muted">{label}</p>
      <p className="mt-0.5 font-medium">{children}</p>
    </div>
  )
}

function Scales({ cells }: { cells: Row[] }) {
  return (
    <Table
      caption="Prix de vente au m² autour de l’adresse (DVF)"
      head={['Échelle', 'Médiane', 'Ventes']}
    >
      {cells.map((c) => (
        <tr key={str(c.cell) || String(c.res)}>
          <td>{SCALES[num(c.res) ?? 0] ?? `H3 ${String(c.res)}`}</td>
          <td>{formatPpsqm(num(c.median_ppsqm)) ?? '—'}</td>
          <td>{num(c.n) ?? '—'}</td>
        </tr>
      ))}
    </Table>
  )
}

/** A sale against the ad: a dot on a strip where the tick is the ad, and the gap in figures. */
function Gap({ value, own, values }: { value: number | null; own: number; values: number[] }) {
  const at = scaleOf([...values, own])
  return (
    <td>
      <span className="flex items-center gap-3">
        <span aria-hidden className="relative h-3 min-w-20 flex-1">
          <span className="absolute inset-x-0 top-1.5 h-px bg-line" />
          <span className="absolute top-0 h-3 w-0.5 bg-accent" style={{ left: `${at(own)}%` }} />
          {value != null && (
            <span
              className="absolute top-0.5 -ml-1 size-2 rounded-full bg-(--series-2)"
              style={{ left: `${at(value)}%` }}
            />
          )}
        </span>
        <span className="w-12 text-right tabular-nums">
          {value != null ? gap(value, own) : '—'}
        </span>
      </span>
    </td>
  )
}

const month = new Intl.DateTimeFormat('fr-FR', { month: 'short', year: 'numeric', timeZone: 'UTC' })

/** « mars 2024 » for a DVF date (« 2024-03-01 »); anything else as it came. */
function saleMonth(date: string): string {
  const at = new Date(date)
  return Number.isNaN(at.getTime()) ? date : month.format(at)
}

function median(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  const mid = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[mid]! : (sorted[mid - 1]! + sorted[mid]!) / 2
}

/** « +3 % », « −8 % », « 0 % »: a sale's €/m² against the ad's. */
function gap(value: number, own: number): string {
  const pct = Math.round((value / own - 1) * 100)
  return pct > 0 ? `+${pct} %` : pct < 0 ? `−${-pct} %` : '0 %'
}

/** « 13 % en dessous », « au même niveau »: the ad's €/m² against the sales' median. */
function versus(own: number, mid: number): string {
  const pct = Math.round((own / mid - 1) * 100)
  const side = ['en dessous', 'au même niveau', 'au-dessus'][Math.sign(pct) + 1]!
  return pct === 0 ? side : `${Math.abs(pct)} % ${side}`
}

/**
 * The sales the ad compares with. For an ad on sale its own line comes first,
 * and each sale says how far its €/m² is from the ad's: a figure, and a dot
 * on a strip where the tick is the ad.
 */
function Sales({ sales, listing }: { sales: Row[]; listing: ListingFull }) {
  const shown = sales.slice(0, 15)
  const own = listing.kind === 'for_sale' ? num(listing.price_per_sqm) : null
  const values = shown.map((s) => num(s.ppsqm)).filter((v) => v != null)
  const mid = median(values)
  const head = ['Vente', 'Distance', 'Surface', 'Prix', '€/m²']
  return (
    <div className="flex flex-col gap-2">
      {mid != null && (
        <p className="text-sm text-muted">
          {formatCount(values.length, 'vente affichée', 'ventes affichées')} · médiane de cet
          échantillon <span className="font-medium text-fg">{formatPpsqm(mid)}</span>
          {own != null && (
            <>
              {' '}
              · ce bien est <span className="font-medium text-fg">{versus(own, mid)}</span>
            </>
          )}
        </p>
      )}
      <Table
        caption="Ventes comparables à proximité"
        head={own != null ? [...head, 'Écart avec ce bien'] : head}
        right={[1, 2, 3, 4]}
      >
        {own != null && (
          <tr className="bg-accent/10 font-medium">
            <td>
              Ce bien <span className="text-xs font-normal text-muted">· en vente</span>
            </td>
            <td className="text-right">—</td>
            <td className="text-right tabular-nums">
              {listing.surface != null ? `${n.format(listing.surface)} m²` : '—'}
            </td>
            <td className="text-right tabular-nums">{formatPrice(listing.price)}</td>
            <td className="text-right tabular-nums">{formatPpsqm(own)}</td>
            <td className="text-xs font-normal text-muted">repère</td>
          </tr>
        )}
        {shown.map((s, i) => (
          <tr key={i}>
            <td>{saleMonth(str(s.date))}</td>
            <td className="text-right text-muted tabular-nums">
              {num(s.dist_m) != null ? `${n.format(num(s.dist_m)!)} m` : '—'}
            </td>
            <td className="text-right tabular-nums">
              {num(s.surface) != null ? `${n.format(num(s.surface)!)} m²` : '—'}
            </td>
            <td className="text-right tabular-nums">{formatPrice(num(s.price))}</td>
            <td className="text-right font-medium tabular-nums">
              {formatPpsqm(num(s.ppsqm)) ?? '—'}
            </td>
            {own != null && <Gap value={num(s.ppsqm)} own={own} values={values} />}
          </tr>
        ))}
      </Table>
      {own != null && (
        <p className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted">
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="h-3 w-0.5 bg-accent" /> €/m² de ce bien
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span aria-hidden className="size-2 rounded-full bg-(--series-2)" /> €/m² de la vente
          </span>
        </p>
      )}
    </div>
  )
}

function Comparables({ cars }: { cars: Row[] }) {
  return (
    <Table caption="Véhicules comparables" head={['Annonce', 'Prix', 'Année', 'Km']}>
      {cars.slice(0, 15).map((c, i) => (
        <tr key={str(c.id) || i}>
          <td>{str(c.title)}</td>
          <td>{formatPrice(num(c.price))}</td>
          <td>{num(c.year) ?? '—'}</td>
          <td>{num(c.mileage_km) != null ? n.format(num(c.mileage_km)!) : '—'}</td>
        </tr>
      ))}
    </Table>
  )
}

function Table({
  caption,
  head,
  right,
  children,
}: {
  caption: string
  head: string[]
  /** The columns of figures, by index: their heading sits right, as they do. */
  right?: number[]
  children: ReactNode
}) {
  return (
    // Focusable so a keyboard user can scroll a table wider than a phone.
    <div
      tabIndex={0}
      role="region"
      aria-label={caption}
      className="relative overflow-x-auto rounded-xl border border-line"
    >
      {/* Tighter on a phone, and no value broken over two lines: five columns
          then fit a 390 px screen. */}
      <table className="w-full text-sm whitespace-nowrap max-sm:text-xs [&_tbody_tr:hover]:bg-panel-hover [&_td]:px-3 [&_td]:py-2 max-sm:[&_td]:px-2 [&_th]:px-3 [&_th]:py-2 max-sm:[&_th]:px-2 [&_tr]:border-t [&_tr]:border-line">
        <caption className="px-3 pt-3 text-left font-medium">{caption}</caption>
        <thead className="text-left text-xs text-muted">
          <tr>
            {head.map((h, i) => (
              <th
                key={h}
                scope="col"
                className={`font-normal ${right?.includes(i) ? 'text-right' : ''}`}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}
