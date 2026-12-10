import type { ReactNode } from 'react'
import type { ListingDetail } from '../../api/client'
import { formatPpsqm, formatPrice } from '../../lib/format'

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
 * « Marché » — why the card says « 28 % sous le marché »: the local median
 * it was compared with, how many sales that median rests on, and the price
 * at every scale around the address. The evidence, not just the verdict.
 */
export function MarketBlock({ detail }: { detail: ListingDetail }) {
  const position = detail.listing.market
  const ref = (position?.market ?? {}) as Row
  const cells = (detail.cells ?? []) as Row[]
  const sales = (detail.sales ?? []) as Row[]
  const comparables = Array.isArray(detail.comparables) ? (detail.comparables as Row[]) : []
  if (!position && cells.length === 0 && sales.length === 0 && comparables.length === 0) return null
  return (
    <section className="flex flex-col gap-4">
      <h2 className="text-lg font-semibold">Marché</h2>
      {position && (
        <Verdict decote={position.decote_pct} confidence={position.confidence} reference={ref} />
      )}
      {cells.length > 0 && <Scales cells={cells} />}
      {sales.length > 0 && <Sales sales={sales} />}
      {comparables.length > 0 && <Comparables cars={comparables} />}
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
    <div className="grid grid-cols-2 gap-3 rounded-xl border border-line bg-panel p-4 text-sm sm:grid-cols-4">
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
          <span className="block text-xs text-muted">confiance {confidence}</span>
        ) : null}
      </Stat>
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

function Sales({ sales }: { sales: Row[] }) {
  return (
    <Table
      caption="Ventes comparables à proximité"
      head={['Date', 'Prix', 'Surface', '€/m²', 'Distance']}
    >
      {sales.slice(0, 15).map((s, i) => (
        <tr key={`${str(s.date)}-${i}`}>
          <td>{str(s.date)}</td>
          <td>{formatPrice(num(s.price))}</td>
          <td>{num(s.surface) != null ? `${n.format(num(s.surface)!)} m²` : '—'}</td>
          <td>{formatPpsqm(num(s.ppsqm)) ?? '—'}</td>
          <td>{num(s.dist_m) != null ? `${n.format(num(s.dist_m)!)} m` : '—'}</td>
        </tr>
      ))}
    </Table>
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
  children,
}: {
  caption: string
  head: string[]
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
      <table className="w-full text-sm whitespace-nowrap max-sm:text-xs [&_td]:px-3 [&_td]:py-1.5 max-sm:[&_td]:px-2 [&_th]:px-3 [&_th]:py-2 max-sm:[&_th]:px-2 [&_tr]:border-t [&_tr]:border-line">
        <caption className="px-3 pt-3 text-left font-medium">{caption}</caption>
        <thead className="text-left text-xs text-muted">
          <tr>
            {head.map((h) => (
              <th key={h} scope="col" className="font-normal">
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
